import assert from "node:assert/strict";
import { canonicalJson, generateAuditHash } from "./audit-hash.js";
import type { AuditInput } from "./audit-hash.js";

// TEST FIXTURE ONLY. This is not Thomas's agreed credit memo schema.
// No Firebase reads/writes, blockchain transactions or approval actions occur.
const sample: AuditInput = {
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
};

let passed = 0;
function check(name: string, verify: () => void) {
  verify();
  passed += 1;
  console.log("PASS:", name);
}

console.log("CORE-16: SHA-256 audit hashing - TEST FIXTURE ONLY");
const first = generateAuditHash(sample);
const second = generateAuditHash(structuredClone(sample));
console.log("Original hash:", first.hash);
console.log("Repeat hash:  ", second.hash);

check("Identical input produces the same hash", () => {
  assert.equal(first.hash, second.hash);
});

check("Object key order, including nested keys, does not change the hash", () => {
  const reordered: AuditInput = {
    underwriterApproval: {
      approvedAt: "2026-11-26T12:00:00.000Z",
      approvedBy: "UNDERWRITER-TEST-001",
      decision: "Approved",
    },
    valuation: { is_demo_estimate: true, estimated_value_eur: 280000 },
    finalCreditMemo: {
      recommendedPrincipalEuro: 240000,
      summary: "TEST DATA ONLY - sample credit memo",
    },
    applicationId: "AL-SPRINT3-HASH-TEST",
  };
  assert.equal(first.hash, generateAuditHash(reordered).hash);
});

check("Changed credit memo produces a different hash", () => {
  const changed = structuredClone(sample);
  changed.finalCreditMemo = { summary: "TEST DATA ONLY - revised credit memo" };
  assert.notEqual(first.hash, generateAuditHash(changed).hash);
});

const changedValuation = structuredClone(sample);
changedValuation.valuation.estimated_value_eur = 281000;
const changedHash = generateAuditHash(changedValuation).hash;
check("Changed valuation produces a different hash", () => {
  assert.notEqual(first.hash, changedHash);
});
console.log("Changed hash: ", changedHash);

check("Changed underwriter approval produces a different hash", () => {
  const changed = structuredClone(sample);
  changed.underwriterApproval.approvedBy = "UNDERWRITER-TEST-002";
  assert.notEqual(first.hash, generateAuditHash(changed).hash);
});

check("Changed application ID produces a different hash", () => {
  assert.notEqual(first.hash,
    generateAuditHash({ ...sample, applicationId: "ANOTHER-APPLICATION" }).hash);
});

check("SHA-256 output is 32 bytes, formatted for a bytes32 contract argument", () => {
  assert.match(first.hash, /^0x[0-9a-f]{64}$/);
});

check("Array order is preserved", () => {
  assert.notEqual(canonicalJson(["a", "b"]), canonicalJson(["b", "a"]));
});

check("Undefined values are rejected instead of silently omitted", () => {
  assert.throws(() => canonicalJson({ missing: undefined }), /plain JSON/);
});

check("Date objects require explicit conversion before hashing", () => {
  assert.throws(() => canonicalJson(new Date("2026-11-26T12:00:00Z")), /plain JSON/);
});

check("Non-finite numbers are rejected", () => {
  assert.throws(() => canonicalJson({ amount: NaN }), /plain JSON/);
});

check("An empty final credit memo is rejected", () => {
  assert.throws(() => generateAuditHash({ ...sample, finalCreditMemo: {} }), /credit memo/);
});

console.log(`All ${passed} hashing checks passed.`);
console.log("Firestore integration and the real credit memo mapping are still pending.");
