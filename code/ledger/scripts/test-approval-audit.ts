import assert from "node:assert/strict";
import { network } from "hardhat";
import { decodeEventLog } from "viem";
import {
  prepareApprovalAudit, readFrozenAudit, assertFrozenContext,
  recordFrozenApprovalAudit, ZERO_HASH,
} from "./approval-audit.ts";
import type { AuditChain, Hex, LoanDetails } from "./approval-audit.ts";

console.log("CORE-16/17 integration checks - FIXTURE + LOCAL BLOCKCHAIN, NO FIREBASE");
const { viem } = await network.create();
const client = await viem.getPublicClient();
if (await client.getChainId() !== 31337) throw new Error("Use local Hardhat (31337).");
const contract = await viem.deployContract("LoanAudit");
const requester = "UNDERWRITER-TEST";
const applicationId = "CORE-INTEGRATION-FIXTURE";
const requestedAt = { seconds: 1795972367, nanoseconds: 938924001 };
const details: LoanDetails = [215000n, 425n, 360n, "BOR-FIXTURE"];
const loan = {
  assignedUnderwriters: [requester],
  aiAssessment: {
    assessmentDate: "2026-11-29T17:12:47.938924+00:00",
    finalCreditMemo: { schemaVersion: 1, summary: "FIXTURE ONLY", recommendation: "DECLINE", conditions: ["Fixture condition"] },
    valuation: { estimated_value_eur: 250000, is_demo_estimate: true, confidence_score: null },
  },
  decisions: { [requester]: { decision: "approved", offeredLoanEuro: 215000, offeredApr: 4.25, note: "EXPLICIT DEMO OVERRIDE - FIXTURE ONLY" } },
};
let passed = 0;
function pass(message: string) { console.log("PASS:", message); passed++; }
const frozen = prepareApprovalAudit(applicationId, loan, requester, requestedAt, details);
assert.equal(frozen.hash, prepareApprovalAudit(applicationId, loan, requester, requestedAt, details).hash);
pass("Identical real-format inputs produce the same hash");
assert.equal((frozen.payload.finalCreditMemo as { recommendation: string }).recommendation, "DECLINE");
assert.equal(frozen.payload.underwriterApproval.decision, "approved");
pass("The AI recommendation and human decision remain separate and unchanged");
assert.throws(() => prepareApprovalAudit(applicationId, loan, requester,
  { ...requestedAt, nanoseconds: 938923999 }, details), /must exist before/);
pass("An assessment one nanosecond after approval is rejected");
assert.throws(() => prepareApprovalAudit(applicationId,
  { ...loan, decisions: { [requester]: { ...loan.decisions[requester], decision: "declined" } } }, requester, requestedAt, details), /human approved/);
pass("A human declined decision cannot create an approval snapshot");
assert.throws(() => prepareApprovalAudit(applicationId, { ...loan, assignedUnderwriters: [] }, requester, requestedAt, details), /must be assigned/);
pass("An unassigned underwriter cannot prepare an approval snapshot");
assert.throws(() => prepareApprovalAudit(applicationId, loan, requester, requestedAt, [216000n, 425n, 360n, "BOR-FIXTURE"]), /must match/);
pass("The offered amount must match the recorded loan terms");
assert.throws(() => prepareApprovalAudit(applicationId, { ...loan, aiAssessment: { ...loan.aiAssessment, finalCreditMemo: undefined } }, requester, requestedAt, details));
pass("A missing final memo is rejected");
assert.throws(() => readFrozenAudit({ ...frozen.payload, valuation: { estimated_value_eur: 1 } }, frozen.hash, applicationId), /does not match/);
pass("Modified frozen data fails its SHA-256 check");
assert.throws(() => assertFrozenContext(frozen, requester, requestedAt, [215000n, 426n, 360n, "BOR-FIXTURE"]), /changed/);
pass("Changing the approved APR after snapshot creation is rejected");
const changed = structuredClone(loan);
changed.aiAssessment.finalCreditMemo.summary = "LATER AI UPDATE";
assert.equal((frozen.payload.finalCreditMemo as { summary: string }).summary, "FIXTURE ONLY");
assert.notEqual(prepareApprovalAudit(applicationId, changed, requester, requestedAt, details).hash, frozen.hash);
pass("A later live assessment does not mutate the frozen snapshot");

const ledger: Record<string, unknown> = { auditPayload: frozen.payload, auditHash: frozen.hash, auditState: "prepared" };
const store = {
  async read() { return structuredClone(ledger); },
  async patch(values: Record<string, unknown>) { Object.assign(ledger, values); },
};
let sends = 0;
const chain: AuditChain = {
  readHash: async (reference) => contract.read.auditHashes([reference]),
  async send(reference, hash) { sends++; return contract.write.recordAudit([reference, hash]); },
  async verifyReceipt(hash, reference, expected) {
    const receipt = await client.waitForTransactionReceipt({ hash });
    assert.equal(receipt.status, "success");
    assert.ok(receipt.logs.some((log) => {
      if (log.address.toLowerCase() !== contract.address.toLowerCase()) return false;
      try {
        const event = decodeEventLog({ abi: contract.abi, data: log.data, topics: log.topics, eventName: "AuditRecorded" });
        return event.args.applicationRef === reference && event.args.auditHash === expected;
      } catch { return false; }
    }));
  },
};
const transactionHash = await recordFrozenApprovalAudit(applicationId, frozen, store, chain);
assert.equal(await contract.read.auditHashes([applicationId]), frozen.hash);
assert.equal(ledger.auditState, "confirmed");
assert.equal(ledger.auditTransactionHash, transactionHash);
assert.equal(sends, 1);
pass("The real audit transaction is confirmed, emitted and read back correctly");
await store.patch({ auditState: "submitted" });
assert.equal(await recordFrozenApprovalAudit(applicationId, frozen, store, chain), transactionHash);
assert.equal(sends, 1);
pass("A saved submitted audit resumes without a duplicate transaction");
delete ledger.auditTransactionHash;
await assert.rejects(() => recordFrozenApprovalAudit(applicationId, frozen, store, chain), /Recover the original/);
assert.equal(sends, 1);
pass("An on-chain audit with a missing saved transaction requires recovery, not a duplicate write");

const otherId = "CORE-INTEGRATION-REVERT-FIXTURE";
const other = prepareApprovalAudit(otherId, loan, requester, requestedAt, details);
const failedLedger: Record<string, unknown> = { auditPayload: other.payload, auditHash: other.hash, auditState: "prepared" };
const failedStore = {
  async read() { return structuredClone(failedLedger); },
  async patch(values: Record<string, unknown>) { Object.assign(failedLedger, values); },
};
const fakeHash = ("0x" + "ab".repeat(32)) as Hex;
await assert.rejects(() => recordFrozenApprovalAudit(otherId, other, failedStore, {
  readHash: async () => ZERO_HASH,
  send: async () => fakeHash,
  verifyReceipt: async () => { throw new Error("SIMULATED REVERT"); },
}), /SIMULATED REVERT/);
assert.notEqual(failedLedger.auditState, "confirmed");
assert.equal(failedLedger.auditTransactionHash, fakeHash);
pass("A rejected receipt is not marked confirmed and retains its transaction reference");
let conflictingSends = 0;
await assert.rejects(() => recordFrozenApprovalAudit(otherId, other, {
  read: async () => ({ auditPayload: other.payload, auditHash: other.hash }), patch: async () => {},
}, {
  readHash: async () => frozen.hash,
  send: async () => { conflictingSends++; return fakeHash; }, verifyReceipt: async () => {},
}), /different audit hash/);
assert.equal(conflictingSends, 0);
pass("An existing different audit hash is never overwritten");
console.log(`All ${passed} integration checks passed.`);
console.log("Firestore transactions and the live web approval still require the user's end-to-end test.");
