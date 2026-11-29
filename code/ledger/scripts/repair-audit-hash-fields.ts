import { applicationDefault, deleteApp, initializeApp } from "firebase-admin/app";
import { getFirestore, Timestamp } from "firebase-admin/firestore";
import { network } from "hardhat";
import { decodeEventLog } from "viem";
import { readFrozenAudit, assertFrozenContext, savedTime } from "./approval-audit.ts";
import { generateLoanNoteHash } from "./loan-note-hash.ts";
import type { Hex, LoanDetails } from "./approval-audit.ts";

// Repairs only the two Firestore hash fields.
// No contract deployments, createLoanNote calls, recordAudit calls or approval actions occur here.

const projectId = process.env.AL_FIREBASE_PROJECT_ID;
const applicationId = process.env.AL_APPROVAL_APPLICATION_ID;
const noteAddress = process.env.AL_LOAN_NOTE_ADDRESS;
const auditAddress = process.env.AL_LOAN_AUDIT_ADDRESS;
if (!projectId || !applicationId || applicationId.includes("/") ||
    applicationId === "." || applicationId === ".." ||
    !noteAddress || !/^0x[0-9a-fA-F]{40}$/.test(noteAddress) ||
    !auditAddress || !/^0x[0-9a-fA-F]{40}$/.test(auditAddress)) {
  throw new Error("Set AL_FIREBASE_PROJECT_ID, AL_APPROVAL_APPLICATION_ID, AL_LOAN_NOTE_ADDRESS and AL_LOAN_AUDIT_ADDRESS.");
}
const firebase = initializeApp({ projectId, credential: applicationDefault() });
const database = getFirestore(firebase);
try {
  const application = database.collection("application").doc(applicationId);
  const initial = await application.get();
  const loan = initial.data();
  const ledger = loan?.approvalLedger;
  if (!loan || loan.status !== "Underwriter Approved" || ledger?.state !== "confirmed" ||
      ledger.auditState !== "confirmed" || loan.loanNoteReference !== applicationId || ledger.chainId !== 31337) {
    throw new Error("This repair requires an already confirmed loan and full audit for the same application on chain 31337.");
  }
  const sameAddress = (value: unknown, expected: string) =>
    typeof value === "string" && value.toLowerCase() === expected.toLowerCase();
  if (!sameAddress(loan.loanNoteContractAddress, noteAddress) ||
      !sameAddress(ledger.contractAddress, noteAddress) ||
      !sameAddress(loan.loanAuditContractAddress, auditAddress) ||
      !sameAddress(ledger.auditContractAddress, auditAddress)) {
    throw new Error("Configured contracts must match the application's saved contract addresses.");
  }
  const requester = loan.approvalRequestedBy;
  const requestedAt = loan.approvalRequestedAt;
  if (typeof requester !== "string" || requester !== ledger.requester ||
      !(requestedAt instanceof Timestamp) || !(ledger.requestedAt instanceof Timestamp) ||
      !requestedAt.isEqual(ledger.requestedAt)) {
    throw new Error("The original approval request no longer matches the confirmed ledger attempt.");
  }
  const financial = loan.financialDetails ?? {};
  const principal = financial.principalEuro;
  const years = financial.mortgageTermYears;
  const percent = financial["APR(%)"];
  const bps = typeof percent === "number" ? Math.round(percent * 100) : NaN;
  if (!Number.isSafeInteger(principal) || principal <= 0 ||
      !Number.isSafeInteger(years) || years <= 0 || !Number.isSafeInteger(years * 12) ||
      !Number.isSafeInteger(bps) || percent < 0 ||
      typeof loan.borrowerPublicId !== "string" || !loan.borrowerPublicId.trim()) {
    throw new Error("The current loan terms are invalid.");
  }
  const details: LoanDetails = [BigInt(principal), BigInt(bps), BigInt(years) * 12n, loan.borrowerPublicId];
  const frozen = readFrozenAudit(ledger.auditPayload, ledger.auditHash, applicationId);
  assertFrozenContext(frozen, requester, savedTime(requestedAt), details);
  const fingerprint = generateLoanNoteHash(applicationId, details);
  if (loan.lendingAuditHash !== undefined && loan.lendingAuditHash !== frozen.hash) {
    throw new Error("An existing lendingAuditHash differs from the verified snapshot; manual review is required.");
  }
  if (loan.loanNoteAuditHash !== undefined && loan.loanNoteAuditHash !== frozen.hash &&
      loan.loanNoteAuditHash !== fingerprint.hash) {
    throw new Error("The existing loanNoteAuditHash is neither the known full audit nor the correct loan fingerprint; it was not overwritten.");
  }

  const { viem } = await network.create();
  const client = await viem.getPublicClient();
  if (await client.getChainId() !== 31337) throw new Error("Use the same local Hardhat chain (31337).");
  const registry = await viem.getContractAt("LoanNoteRegistry", noteAddress as Hex);
  const audit = await viem.getContractAt("LoanAudit", auditAddress as Hex);
  if (!(await client.getCode({ address: registry.address })) || !(await client.getCode({ address: audit.address }))) {
    throw new Error("The original contract deployments are missing. Keep the original Hardhat node running.");
  }
  const note = await registry.read.loanNotes([applicationId]);
  if (!Array.isArray(note) || note[0] !== details[0] || note[1] !== details[1] ||
      note[2] !== details[2] || note[3] !== details[3]) {
    throw new Error("The live blockchain loan note differs from the confirmed application.");
  }
  if (await audit.read.auditHashes([applicationId]) !== frozen.hash) {
    throw new Error("The live blockchain lending-audit hash differs from the frozen snapshot.");
  }
  const noteHash = loan.loanNoteTransactionHash;
  const auditHash = loan.loanAuditTransactionHash;
  if (typeof noteHash !== "string" || !/^0x[0-9a-fA-F]{64}$/.test(noteHash) ||
      typeof auditHash !== "string" || !/^0x[0-9a-fA-F]{64}$/.test(auditHash) ||
      noteHash !== ledger.transactionHash || auditHash !== ledger.auditTransactionHash) {
    throw new Error("The saved transaction references are missing or inconsistent.");
  }
  const [noteReceipt, auditReceipt] = await Promise.all([
    client.getTransactionReceipt({ hash: noteHash as Hex }),
    client.getTransactionReceipt({ hash: auditHash as Hex }),
  ]);
  if (noteReceipt.status !== "success" || auditReceipt.status !== "success" ||
      !sameAddress(noteReceipt.to, noteAddress) || !sameAddress(auditReceipt.to, auditAddress)) {
    throw new Error("The original successful transaction receipts could not be verified against the saved contracts.");
  }
  const matches = auditReceipt.logs.some((log) => {
    if (!sameAddress(log.address, auditAddress)) return false;
    try {
      const event = decodeEventLog({ abi: audit.abi, data: log.data, topics: log.topics, eventName: "AuditRecorded" });
      return event.args.applicationRef === applicationId && event.args.auditHash === frozen.hash;
    } catch { return false; }
  });
  if (!matches) throw new Error("The audit receipt has no matching application/hash event.");

  if (loan.loanNoteAuditHash === fingerprint.hash && loan.lendingAuditHash === frozen.hash) {
    console.log("Both hash fields are already correct; no write was needed.");
  } else {
    await database.runTransaction(async (transaction) => {
      const current = await transaction.get(application);
      if (!current.exists || !initial.updateTime || !current.updateTime?.isEqual(initial.updateTime)) {
        throw new Error("The application changed during verification. Run this repair again to recheck it.");
      }
      transaction.update(application, {
        loanNoteAuditHash: fingerprint.hash,
        lendingAuditHash: frozen.hash,
      });
    });
    console.log("Repaired hash fields on:", application.path);
  }
  console.log("AL-Web loan-note JSON:", fingerprint.serialized);
  console.log("loanNoteAuditHash:", fingerprint.hash);
  console.log("lendingAuditHash (verified on-chain, preserved):", frozen.hash);
  console.log("No blockchain transactions were submitted. Refresh AL-Web and run its check again.");
} finally {
  try {
    await database.terminate();
  } finally {
    await deleteApp(firebase);
  }
}
