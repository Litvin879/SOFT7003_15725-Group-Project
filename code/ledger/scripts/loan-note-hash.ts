import { createHash } from "node:crypto";

export function generateLoanNoteHash(
  applicationRef: string,
  details: readonly [bigint, bigint, bigint, string],
) {
  const [principal, apr, months, borrowerPublicId] = details;
  const principalEuro = Number(principal);
  const aprBasisPoints = Number(apr);
  const termMonths = Number(months);
  if (!applicationRef || !borrowerPublicId ||
      !Number.isSafeInteger(principalEuro) || principalEuro <= 0 ||
      !Number.isSafeInteger(aprBasisPoints) || aprBasisPoints < 0 ||
      !Number.isSafeInteger(termMonths) || termMonths <= 0) {
    throw new Error("The five loan-note values must be present and valid before hashing.");
  }
  const record = {
    applicationRef,
    principalEuro,
    aprBasisPoints,
    termMonths,
    borrowerPublicId,
  };
  const serialized = JSON.stringify(record);
  const hash = ("0x" + createHash("sha256").update(serialized, "utf8").digest("hex")) as `0x${string}`;
  return { record, serialized, hash };
}
