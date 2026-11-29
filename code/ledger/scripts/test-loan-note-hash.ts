import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { generateLoanNoteHash } from "./loan-note-hash.ts";

// Format checks only. No Firebase connection or blockchain writes.
type WebApplication = {
  id: string; loanAmount?: number | null; interestRate?: number | null;
  termYears?: number | null; borrowerPublicId?: string | null; auditHash?: string;
};
function auditRecord(app: WebApplication) {
  return {
    applicationRef: app.id,
    principalEuro: app.loanAmount ?? null,
    aprBasisPoints: app.interestRate != null ? Math.round(app.interestRate * 100) : null,
    termMonths: app.termYears != null ? Math.round(app.termYears * 12) : null,
    borrowerPublicId: app.borrowerPublicId ?? null,
  };
}
async function sha256Hex(text: string) {
  const bytes = await webcrypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
const cleanHash = (hash: unknown) => String(hash ?? "").trim().toLowerCase().replace(/^0x/, "");
async function matches(app: WebApplication) {
  return cleanHash(app.auditHash) === await sha256Hex(JSON.stringify(auditRecord(app)));
}

console.log("Loan-note hash format checks - Node SHA-256 vs AL-Web/Web Crypto");
const app: WebApplication = {
  id: "W6d3LQjkTdzBblWDqhQM", loanAmount: 215000, interestRate: 3.75,
  termYears: 30, borrowerPublicId: "BOR-BXSD-VTJZ-2J2A",
};
const node = generateLoanNoteHash(app.id, [215000n, 375n, 360n, app.borrowerPublicId!]);
app.auditHash = node.hash;
let passed = 0;
function pass(message: string) { console.log("PASS:", message); passed++; }
assert.equal(node.serialized, '{"applicationRef":"W6d3LQjkTdzBblWDqhQM","principalEuro":215000,"aprBasisPoints":375,"termMonths":360,"borrowerPublicId":"BOR-BXSD-VTJZ-2J2A"}');
pass("The exact key order, number types and compact JSON match AL-Web");
assert.ok(await matches(app));
pass("Node SHA-256 equals AL-Web Web Crypto for the same loan record");
assert.ok(await matches({ ...app, auditHash: node.hash.slice(2).toUpperCase() }));
pass("The web comparison accepts the optional prefix and hex case");
assert.equal(await matches({ ...app, borrowerPublicId: "BORROWER-DEMO-010" }), false);
pass("A placeholder borrower reference does not match the real reference");
assert.equal(await matches({ ...app, interestRate: 4.25 }), false);
pass("A changed APR fails verification");
assert.equal(await matches({ ...app, termYears: null }), false);
pass("A missing term hashed as null fails verification");
const sorted = Object.fromEntries(Object.entries(node.record).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
assert.notEqual(await sha256Hex(JSON.stringify(sorted)), cleanHash(node.hash));
pass("Canonical sorting is correctly NOT applied to the five-field fingerprint");
assert.throws(() => generateLoanNoteHash(app.id, [215000n, 375n, 360n, ""]), /must be present/);
pass("The backend rejects an incomplete loan record");
console.log("Loan-note fingerprint (known format vector):", node.hash);
console.log(`All ${passed} loan-note format checks passed.`);
