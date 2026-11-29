import { generateAuditHash, canonicalJson } from "./audit-hash.ts";
import type { JsonValue } from "./audit-hash.ts";

export type Hex = `0x${string}`;
export type FrozenAudit = ReturnType<typeof generateAuditHash>;
export type LoanDetails = readonly [bigint, bigint, bigint, string];
export type SavedTime = { seconds: number; nanoseconds: number };
export const ZERO_HASH = ("0x" + "00".repeat(32)) as Hex;

function object(value: unknown, label: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${label} must be an object.`);
  }
  return value as Record<string, unknown>;
}

// Convert actual Firestore timestamps explicitly; preserve nanosecond precision.
// Memo text and arrays retain their original contents and order.
export function plainAuditValue(value: unknown): JsonValue {
  if (value === null || typeof value === "string" || typeof value === "boolean") return value;
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (Array.isArray(value)) return Array.from(value, plainAuditValue);
  if (typeof value === "object" && value !== null) {
    const data = value as Record<string, unknown>;
    if (typeof data.toMillis === "function" && Number.isSafeInteger(data.seconds) &&
        Number.isInteger(data.nanoseconds) && (data.nanoseconds as number) >= 0 &&
        (data.nanoseconds as number) < 1e9) {
      return { seconds: data.seconds as number, nanoseconds: data.nanoseconds as number };
    }
    if (Object.getPrototypeOf(value) === Object.prototype) {
      return Object.fromEntries(Object.entries(data).map(([key, item]) => [key, plainAuditValue(item)]));
    }
  }
  throw new Error("Audit inputs must contain plain JSON or Firestore timestamps; undefined and non-finite values are rejected.");
}

export function savedTime(value: unknown): SavedTime {
  const time = object(value, "Approval timestamp");
  if (!Number.isSafeInteger(time.seconds) || !Number.isInteger(time.nanoseconds) ||
      (time.nanoseconds as number) < 0 || (time.nanoseconds as number) >= 1e9) {
    throw new Error("Approval timestamp must preserve seconds and nanoseconds.");
  }
  return { seconds: time.seconds as number, nanoseconds: time.nanoseconds as number };
}

// Parse Python's ISO date strings without discarding their microseconds.
function assessmentNanoseconds(value: unknown): bigint {
  if (typeof value !== "string") throw new Error("aiAssessment.assessmentDate must be an ISO date string.");
  const match = /^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)$/.exec(value);
  if (!match) throw new Error("The AI assessment date must include its timezone.");
  const milliseconds = Date.parse(match[1] + match[3]);
  if (!Number.isFinite(milliseconds)) throw new Error("The AI assessment date is invalid.");
  return BigInt(milliseconds) * 1_000_000n + BigInt((match[2] ?? "").padEnd(9, "0"));
}

function safeNumber(value: bigint, label: string): number {
  const number = Number(value);
  if (!Number.isSafeInteger(number)) throw new Error(`${label} exceeds the supported integer range.`);
  return number;
}

export function prepareApprovalAudit(
  applicationId: string,
  loan: Record<string, unknown>,
  requester: string,
  requestedAt: SavedTime,
  details: LoanDetails,
): FrozenAudit {
  const assessment = object(loan.aiAssessment, "aiAssessment");
  const time = savedTime(requestedAt);
  const requestedNanos = BigInt(time.seconds) * 1_000_000_000n + BigInt(time.nanoseconds);
  if (assessmentNanoseconds(assessment.assessmentDate) > requestedNanos) {
    throw new Error("The AI assessment must exist before the underwriter requests approval. Use the correct reviewed assessment.");
  }
  if (!Array.isArray(loan.assignedUnderwriters) || !loan.assignedUnderwriters.includes(requester)) {
    throw new Error("The approving underwriter must be assigned to this application.");
  }
  const decisions = object(loan.decisions, "decisions");
  const decision = object(decisions[requester], "The requester's decision");
  if (decision.decision !== "approved") throw new Error("A matching human approved decision is required.");

  const [principal, apr, months, borrower] = details;
  const principalEuro = safeNumber(principal, "Principal");
  const aprBasisPoints = safeNumber(apr, "APR");
  const termMonths = safeNumber(months, "Term");
  if (decision.offeredLoanEuro !== principalEuro || typeof decision.offeredApr !== "number" ||
      !Number.isFinite(decision.offeredApr) || Math.round(decision.offeredApr * 100) !== aprBasisPoints) {
    throw new Error("The underwriter's offered loan amount and APR must match financialDetails.");
  }

  const finalCreditMemo = plainAuditValue(assessment.finalCreditMemo);
  if (typeof finalCreditMemo !== "string" &&
      (!finalCreditMemo || Array.isArray(finalCreditMemo) || typeof finalCreditMemo !== "object")) {
    throw new Error("aiAssessment.finalCreditMemo must be memo text or a JSON object.");
  }
  const valuation = plainAuditValue(assessment.valuation);
  if (!valuation || Array.isArray(valuation) || typeof valuation !== "object") {
    throw new Error("aiAssessment.valuation must be a JSON object.");
  }
  return generateAuditHash({
    applicationId,
    finalCreditMemo,
    valuation,
    underwriterApproval: {
      decision: "approved",
      approvedBy: requester,
      approvalRequestedAt: time,
      assessmentDate: assessment.assessmentDate as string,
      decisionRecord: plainAuditValue(decision),
      loanTerms: { principalEuro, aprBasisPoints, termMonths, borrowerPublicId: borrower },
    },
  });
}

export function readFrozenAudit(payload: unknown, hash: unknown, applicationId: string): FrozenAudit {
  const data = object(payload, "The frozen audit payload");
  if (data.schemaVersion !== 1 || data.applicationId !== applicationId) {
    throw new Error("The frozen audit payload belongs to a different schema or application.");
  }
  const result = generateAuditHash({
    applicationId,
    finalCreditMemo: data.finalCreditMemo as FrozenAudit["payload"]["finalCreditMemo"],
    valuation: data.valuation as FrozenAudit["payload"]["valuation"],
    underwriterApproval: data.underwriterApproval as FrozenAudit["payload"]["underwriterApproval"],
  });
  if (result.hash !== hash || canonicalJson(result.payload) !== canonicalJson(data)) {
    throw new Error("The saved audit snapshot does not match its SHA-256 hash.");
  }
  return result;
}

export function assertFrozenContext(
  audit: FrozenAudit, requester: string, requestedAt: SavedTime, details: LoanDetails,
): void {
  const approval = object(audit.payload.underwriterApproval, "Frozen underwriter approval");
  const [principal, apr, months, borrower] = details;
  const expectedTerms = {
    principalEuro: safeNumber(principal, "Principal"),
    aprBasisPoints: safeNumber(apr, "APR"),
    termMonths: safeNumber(months, "Term"), borrowerPublicId: borrower,
  };
  if (approval.decision !== "approved" || approval.approvedBy !== requester ||
      canonicalJson(approval.approvalRequestedAt) !== canonicalJson(savedTime(requestedAt)) ||
      canonicalJson(approval.loanTerms) !== canonicalJson(expectedTerms)) {
    throw new Error("The request or loan terms changed after the audit snapshot was captured.");
  }
}

export interface AuditStore {
  read(): Promise<Record<string, unknown>>;
  patch(values: Record<string, unknown>): Promise<void>;
}
export interface AuditChain {
  readHash(reference: string): Promise<Hex>;
  send(reference: string, hash: Hex): Promise<Hex>;
  verifyReceipt(transactionHash: Hex, reference: string, hash: Hex): Promise<void>;
}

// Called after the loan-note receipt and loan details have been verified.
// The frozen payload, never a new AI assessment, supplies the audit hash.
export async function recordFrozenApprovalAudit(
  applicationId: string, expected: FrozenAudit, store: AuditStore, chain: AuditChain,
): Promise<Hex> {
  const ledger = await store.read();
  const frozen = readFrozenAudit(ledger.auditPayload, ledger.auditHash, applicationId);
  if (frozen.hash !== expected.hash) throw new Error("The audit attempt changed during processing.");
  if (ledger.auditState === "failed") throw new Error("The previous audit transaction failed. Inspect the saved transaction before retrying.");
  let transactionHash = ledger.auditTransactionHash;
  if (transactionHash !== undefined &&
      (typeof transactionHash !== "string" || !/^0x[0-9a-fA-F]{64}$/.test(transactionHash))) {
    throw new Error("The saved audit transaction hash is invalid.");
  }
  if (!transactionHash) {
    const existing = await chain.readHash(applicationId);
    if (existing !== ZERO_HASH) {
      throw new Error(existing === frozen.hash
        ? "The audit is already on chain but its transaction was not saved. Recover the original transaction before retrying; no duplicate was sent."
        : "A different audit hash already exists for this application. It cannot be overwritten.");
    }
    transactionHash = await chain.send(applicationId, frozen.hash);
    if (typeof transactionHash !== "string" || !/^0x[0-9a-fA-F]{64}$/.test(transactionHash)) {
      throw new Error("The audit contract returned an invalid transaction hash.");
    }
    console.log("Hardhat audit transaction:", transactionHash);
    // Persist the hash before waiting, so a submitted attempt can resume.
    await store.patch({ auditState: "submitted", auditTransactionHash: transactionHash });
  }
  await chain.verifyReceipt(transactionHash as Hex, applicationId, frozen.hash);
  const storedHash = await chain.readHash(applicationId);
  if (storedHash !== frozen.hash) throw new Error("The retrieved blockchain audit hash does not match the frozen snapshot.");
  await store.patch({ auditState: "confirmed" });
  console.log("Generated audit hash:", frozen.hash);
  console.log("Retrieved audit hash:", storedHash);
  return transactionHash as Hex;
}
