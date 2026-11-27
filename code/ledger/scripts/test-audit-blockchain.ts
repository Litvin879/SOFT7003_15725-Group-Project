import assert from "node:assert/strict";
import { network } from "hardhat";
import { decodeEventLog } from "viem";
import type { Address, Hex } from "viem";
import { generateAuditHash } from "./audit-hash.ts";

console.log("CORE-17: blockchain audit storage - TEST FIXTURE ONLY");
const { viem } = await network.create();
const client = await viem.getPublicClient();
const chainId = await client.getChainId();
if (chainId !== 31337) {
  throw new Error("Run this demo on your local Hardhat chain (ID 31337).");
}
const [issuer, other] = await viem.getWalletClients();
if (!issuer || !other) {
  throw new Error("This test requires two local Hardhat accounts.");
}

// A fresh audit contract on every run makes this test repeatable.
const audit = await viem.deployContract("LoanAudit", [], {
  client: { wallet: issuer },
});

// Matches the CORE-16 fixture. Replace with an agreed real-data mapping later.
const { hash } = generateAuditHash({
  applicationId: "AL-SPRINT3-HASH-TEST",
  finalCreditMemo: {
    summary: "TEST DATA ONLY - sample credit memo",
    recommendedPrincipalEuro: 240000,
  },
  valuation: {
    estimated_value_eur: 280000,
    is_demo_estimate: true,
  },
  underwriterApproval: {
    decision: "Approved",
    approvedBy: "UNDERWRITER-TEST-001",
    approvedAt: "2026-11-26T12:00:00.000Z",
  },
});
const reference = "AL-SPRINT3-HASH-TEST";
console.log("Chain ID:", chainId);
console.log("Audit contract:", audit.address);
console.log("Application reference:", reference);
console.log("Generated audit hash:", hash);

let passed = 0;
function pass(message: string) {
  passed += 1;
  console.log("PASS:", message);
}

assert.equal((await audit.read.issuer()).toLowerCase(), issuer.account.address.toLowerCase());
pass("The deploying ledger account is the authorised issuer");

const transactionHash = await audit.write.recordAudit([reference, hash]);
console.log("Audit transaction hash:", transactionHash);
const receipt = await client.waitForTransactionReceipt({ hash: transactionHash });
assert.equal(receipt.status, "success");
console.log("Transaction status:", receipt.status);
console.log("Block number:", receipt.blockNumber.toString());
pass("The audit transaction was mined successfully");

const storedHash = await audit.read.auditHashes([reference]);
console.log("Retrieved audit hash:", storedHash);
assert.equal(storedHash, hash);
pass("The retrieved blockchain hash matches the generated SHA-256 hash");

const eventLog = receipt.logs.find((log) =>
  log.address.toLowerCase() === audit.address.toLowerCase());
assert.ok(eventLog, "AuditRecorded log is missing");
const event = decodeEventLog({
  abi: audit.abi,
  data: eventLog.data,
  topics: eventLog.topics,
  eventName: "AuditRecorded",
});
assert.equal(event.args.applicationRef, reference);
assert.equal(event.args.auditHash, hash);
assert.equal(event.args.recordedBy.toLowerCase(), issuer.account.address.toLowerCase());
pass("The transaction event contains the matching reference, hash and issuer");

// Negative checks execute the contract using eth_call and verify its exact
// rejection reason. These simulations do not submit additional transactions.
async function expectRejection(
  label: string,
  applicationRef: string,
  auditHash: Hex,
  account: Address,
  reason: RegExp,
) {
  await assert.rejects(() => client.simulateContract({
    address: audit.address,
    abi: audit.abi,
    functionName: "recordAudit",
    args: [applicationRef, auditHash],
    account,
  }), reason);
  pass(label + " (contract simulation)");
}

await expectRejection("An existing audit cannot be overwritten",
  reference, hash, issuer.account.address, /Audit already recorded/);
const zeroHash = ("0x" + "00".repeat(32)) as Hex;
await expectRejection("An all-zero hash is rejected",
  "AL-TEST-ZERO", zeroHash, issuer.account.address, /Audit hash is required/);
await expectRejection("An empty application reference is rejected",
  "", hash, issuer.account.address, /Application reference required/);
await expectRejection("Another blockchain account cannot record an audit",
  "AL-TEST-UNAUTHORISED", hash, other.account.address, /Only the issuer can record audits/);

assert.equal(await audit.read.auditHashes([reference]), hash);
assert.equal(await audit.read.auditHashes(["AL-TEST-ZERO"]), zeroHash);
assert.equal(await audit.read.auditHashes([""]), zeroHash);
assert.equal(await audit.read.auditHashes(["AL-TEST-UNAUTHORISED"]), zeroHash);
pass("The original audit remains intact and rejected entries are absent");

console.log(`All ${passed} blockchain audit checks passed.`);
console.log("This address is a test deployment; Firestore integration is still pending.");
