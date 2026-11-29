import { createHash } from "node:crypto";
import { applicationDefault, deleteApp, initializeApp } from "firebase-admin/app";
import { getFirestore, Timestamp } from "firebase-admin/firestore";
import { canonicalJson, generateAuditHash } from "./audit-hash.ts";
import type { AuditInput } from "./audit-hash.ts";

const projectId = process.env.AL_FIREBASE_PROJECT_ID;
const applicationId = process.env.AL_AUDIT_APPLICATION_ID;
if (!projectId || !applicationId || applicationId.includes("/") ||
    applicationId === "." || applicationId === "..") {
  throw new Error("Set AL_FIREBASE_PROJECT_ID and AL_AUDIT_APPLICATION_ID to a valid application document ID.");
}

const firebase = initializeApp({ projectId, credential: applicationDefault() });
const database = getFirestore(firebase);
try {
  const snapshot = await database.collection("application").doc(applicationId).get();
  const application = snapshot.data();
  if (!application) throw new Error(`Application not found: application/${applicationId}`);

  const assessment = application.aiAssessment;
  const memo = assessment?.finalCreditMemo;
  const valuation = assessment?.valuation;
  const hasMemo = typeof memo === "string" ? memo.trim().length > 0 :
    memo !== null && typeof memo === "object" && !Array.isArray(memo) && Object.keys(memo).length > 0;
  const hasValuation = valuation !== null && typeof valuation === "object" &&
    !Array.isArray(valuation) && Object.keys(valuation).length > 0;

  console.log("CORE audit input preview - READ ONLY");
  console.log("Application:", snapshot.ref.path);
  console.log("Application status:", application.status ?? "MISSING");
  console.log("Assessment date:", assessment?.assessmentDate ?? "MISSING");
  console.log("Final memo: aiAssessment.finalCreditMemo:", hasMemo ? "FOUND" : "MISSING");
  console.log("Valuation: aiAssessment.valuation:", hasValuation ? "FOUND" : "MISSING");
  console.log("AI recommendation:", assessment?.recommendation ?? memo?.recommendation ?? "MISSING");

  if (!hasMemo || !hasValuation) {
    throw new Error("Both the real final credit memo and valuation must be on THIS application before an approval audit can be prepared.");
  }

  // These two digests verify the real assessment inputs independently. They
  // are NOT the final lending audit hash: no approval is represented by them.
  const digest = (value: unknown) => "0x" + createHash("sha256")
    .update(canonicalJson(value), "utf8").digest("hex");
  console.log("Credit memo component SHA-256:", digest(memo));
  console.log("Valuation component SHA-256:", digest(valuation));

  const requester = application.approvalRequestedBy;
  const requestedAt = application.approvalRequestedAt;
  const ledger = application.approvalLedger;
  const decision = typeof requester === "string" ? application.decisions?.[requester] : undefined;
  const confirmed = application.status === "Underwriter Approved" &&
    ledger?.state === "confirmed" && typeof requester === "string" && requester.length > 0 &&
    requestedAt instanceof Timestamp && ledger.requester === requester &&
    ledger.requestedAt instanceof Timestamp && ledger.requestedAt.isEqual(requestedAt) &&
    typeof application.loanNoteTransactionHash === "string" &&
    /^0x[0-9a-fA-F]{64}$/.test(application.loanNoteTransactionHash) &&
    application.loanNoteTransactionHash === ledger.transactionHash &&
    application.loanNoteReference === applicationId;

  if (!confirmed || (decision !== undefined && decision.decision !== "approved")) {
    console.log("Final approval audit: NOT READY - no matching confirmed human approval/loan note.");
    console.log("The assessment inputs above were checked; no human approval was invented.");
    console.log("Use a test application that has its own memo, valuation and genuine underwriter approval for the next integration step.");
  } else {
    const financial = application.financialDetails ?? {};
    const principal = financial.principalEuro;
    const years = financial.mortgageTermYears;
    const apr = financial["APR(%)"];
    const aprBasisPoints = typeof apr === "number" ? Math.round(apr * 100) : NaN;
    const borrower = application.borrowerPublicId;
    if (!Number.isSafeInteger(principal) || principal <= 0 ||
        !Number.isSafeInteger(years) || years <= 0 || !Number.isSafeInteger(years * 12) ||
        !Number.isSafeInteger(aprBasisPoints) || apr < 0 ||
        typeof borrower !== "string" || !borrower.trim()) {
      throw new Error("The application's principal, APR, term or borrower public reference is invalid.");
    }

    const input: AuditInput = {
      applicationId,
      finalCreditMemo: memo,
      valuation,
      underwriterApproval: {
        decision: "approved",
        approvedBy: requester,
        // Preserve the actual stored timestamp's full precision.
        approvalRequestedAt: { seconds: requestedAt.seconds, nanoseconds: requestedAt.nanoseconds },
        loanTerms: { principalEuro: principal, aprBasisPoints, termMonths: years * 12, borrowerPublicId: borrower },
      },
    };
    const first = generateAuditHash(input);
    const repeat = generateAuditHash(input);
    if (first.hash !== repeat.hash) throw new Error("Identical inputs unexpectedly produced different hashes.");
    console.log("Current-data audit preview:", first.hash);
    console.log("Repeat hash:", repeat.hash);
    console.log("Identical-input check: PASS");
    console.log("This preview combines current data. It is not proof that the current assessment was present when the underwriter approved.");
    console.log("Next integration step: freeze the agreed payload at approval and record/verify it with LoanAudit.");
  }
  console.log("No database or blockchain changes were made.");
} finally {
  try {
    await database.terminate();
  } finally {
    await deleteApp(firebase);
  }
}
