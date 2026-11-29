import { createHash } from "node:crypto";

export type JsonValue =
  | null | boolean | number | string
  | JsonValue[] | { [key: string]: JsonValue };

export interface AuditInput {
  applicationId: string;
  finalCreditMemo: string | { [key: string]: JsonValue };
  valuation: { [key: string]: JsonValue };
  underwriterApproval: { [key: string]: JsonValue };
}

// Sort object keys at every level. Array order and text are preserved.
// Only plain JSON data is accepted: convert Firestore timestamps explicitly
// before hashing. Do not generate a new approval time on each hash attempt.
export function canonicalJson(value: unknown): string {
  if (value === null) return "null";
  if (typeof value === "string" || typeof value === "boolean") {
    return JSON.stringify(value);
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    // Array.from also visits empty slots, so sparse arrays are rejected.
    return "[" + Array.from(value, canonicalJson).join(",") + "]";
  }
  if (typeof value === "object" && value !== null &&
      Object.getPrototypeOf(value) === Object.prototype) {
    const object = value as Record<string, unknown>;
    return "{" + Object.keys(object).sort().map((key) =>
      JSON.stringify(key) + ":" + canonicalJson(object[key])
    ).join(",") + "}";
  }
  throw new Error("Audit data must contain only plain JSON values and finite numbers.");
}

function nonEmptyObject(value: unknown): boolean {
  return typeof value === "object" && value !== null &&
    Object.getPrototypeOf(value) === Object.prototype &&
    Object.keys(value).length > 0;
}

export function generateAuditHash(input: AuditInput) {
  if (typeof input.applicationId !== "string" || !input.applicationId.trim()) {
    throw new Error("Application ID is required.");
  }
  const memo = input.finalCreditMemo;
  if (!(typeof memo === "string" ? memo.trim().length > 0 : nonEmptyObject(memo))) {
    throw new Error("Final credit memo is required.");
  }
  if (!nonEmptyObject(input.valuation) || !nonEmptyObject(input.underwriterApproval)) {
    throw new Error("Valuation and underwriter approval are required.");
  }

  // Hash only the agreed audit inputs, excluding changing ledger/status fields.
  const payload = {
    schemaVersion: 1,
    applicationId: input.applicationId,
    finalCreditMemo: input.finalCreditMemo,
    valuation: input.valuation,
    underwriterApproval: input.underwriterApproval,
  };
  const serialized = canonicalJson(payload);
  const hash = ("0x" + createHash("sha256").update(serialized, "utf8").digest("hex")) as `0x${string}`;
  return { payload, serialized, hash };
}
