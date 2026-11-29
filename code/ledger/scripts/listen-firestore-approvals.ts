import { randomInt } from "node:crypto";
import { applicationDefault, deleteApp, initializeApp } from "firebase-admin/app";
import { getFirestore, Timestamp } from "firebase-admin/firestore";
import type { DocumentData } from "firebase-admin/firestore";
import { network } from "hardhat";
import { decodeEventLog } from "viem";
import { generateLoanNoteHash } from "./loan-note-hash.ts";
import {
  prepareApprovalAudit, readFrozenAudit, assertFrozenContext,
  recordFrozenApprovalAudit, savedTime,
} from "./approval-audit.ts";

type Hex = `0x${string}`;

const projectId = process.env.AL_FIREBASE_PROJECT_ID;
const contractAddress = process.env.AL_LOAN_NOTE_ADDRESS;
const applicationId = process.env.AL_APPROVAL_APPLICATION_ID;
const auditAddress = process.env.AL_LOAN_AUDIT_ADDRESS;
if (!auditAddress || !/^0x[0-9a-fA-F]{40}$/.test(auditAddress)) {
  throw new Error("Set AL_LOAN_AUDIT_ADDRESS to the deployed LoanAudit contract address.");
}

if (!projectId || !contractAddress || !/^0x[0-9a-fA-F]{40}$/.test(contractAddress)) {
  throw new Error("Set AL_FIREBASE_PROJECT_ID and AL_LOAN_NOTE_ADDRESS.");
}
if (!applicationId || applicationId.includes("/")) {
  throw new Error("Set AL_APPROVAL_APPLICATION_ID to a fresh test document's ID.");
}

const firebase = initializeApp({ projectId, credential: applicationDefault() });
const database = getFirestore(firebase);
const application = database.collection("application").doc(applicationId);
const approvedStatus = "Underwriter Approved";
const { viem } = await network.create();
const client = await viem.getPublicClient();
const chainId = await client.getChainId();
if (chainId !== 31337) throw new Error("Use the local Hardhat demo chain (31337).");
const registry = await viem.getContractAt("LoanNoteRegistry", contractAddress as Hex);

if (!(await client.getCode({ address: registry.address }))) {
  throw new Error("Deploy LoanNoteRegistry on the running Hardhat node first.");
}
const auditRegistry = await viem.getContractAt("LoanAudit", auditAddress as Hex);
if (auditRegistry.address.toLowerCase() === registry.address.toLowerCase()) {
  throw new Error("LoanNoteRegistry and LoanAudit must be different deployed contracts.");
}
if (!(await client.getCode({ address: auditRegistry.address }))) {
  throw new Error("Deploy LoanAudit on the running Hardhat node first.");
}
const [wallet] = await viem.getWalletClients();
const registryIssuer = await registry.read.issuer();
if (!wallet || typeof registryIssuer !== "string" || registryIssuer.toLowerCase() !== wallet.account.address.toLowerCase() ||
    (await auditRegistry.read.issuer()).toLowerCase() !== wallet.account.address.toLowerCase()) {
  throw new Error("The listener's Hardhat account must be the issuer of BOTH contracts.");
}

async function readLoanNote(reference: string) {
  const result = await registry.read.loanNotes([reference]);
  if (!Array.isArray(result)) throw new Error("LoanNoteRegistry returned an unexpected loan record.");
  const [principal, apr, months, borrower] = result;
  if (typeof principal !== "bigint" || typeof apr !== "bigint" ||
      typeof months !== "bigint" || typeof borrower !== "string") {
    throw new Error("LoanNoteRegistry's loan fields do not match the expected contract interface.");
  }
  return [principal, apr, months, borrower] as const;
}
// Check both mapping interfaces up front, including after a local-node reset.
await readLoanNote(application.id);
await auditRegistry.read.auditHashes([application.id]);


// No I, O, 0 or 1, to make references easier to read aloud and copy.
const referenceAlphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

function generateBorrowerPublicId() {
  const characters = Array.from({ length: 12 }, () =>
    referenceAlphabet[randomInt(referenceAlphabet.length)]
  ).join("");
  return `BOR-${characters.slice(0, 4)}-${characters.slice(4, 8)}-${characters.slice(8)}`;
}

function savedPublicId(value: unknown, location: string): string | undefined {
  if (value === undefined || value === null) return undefined;
  // Also accept existing demo references; never silently replace one.
  if (typeof value !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(value)) {
    throw new Error(`Invalid borrowerPublicId at ${location}. Check the existing reference.`);
  }
  return value;
}

async function ensureBorrowerPublicId() {
  const result = await database.runTransaction(async (transaction) => {
    const loan = (await transaction.get(application)).data();
    if (!loan) throw new Error(`Application not found: ${application.path}`);

    // Existing attempts may already refer to an on-chain note. Leave them intact.
    if (loan.loanNoteTransactionHash || loan.status === approvedStatus || loan.approvalLedger) return;

    const borrowerId = loan.borrowerID;
    if (typeof borrowerId !== "string" || !borrowerId || borrowerId.includes("/") ||
        borrowerId === "." || borrowerId === "..") {
      throw new Error("The application needs a valid borrowerID (the borrower's Firebase UID).");
    }

    const borrowerProfile = database.collection("users").doc(borrowerId);
    const profile = await transaction.get(borrowerProfile);
    if (!profile.exists || profile.get("role") !== "Borrower") {
      throw new Error("The application's borrowerID must identify an existing Borrower profile.");
    }

    const profileId = savedPublicId(profile.get("borrowerPublicId"), "the borrower profile");
    const applicationPublicId = savedPublicId(loan.borrowerPublicId, application.path);
    if (profileId && applicationPublicId && profileId !== applicationPublicId) {
      throw new Error("The application and borrower profile have different public references. Check them before approval.");
    }

    const existingId = profileId ?? applicationPublicId;
    // Registry documents are backend-only: the supplied rules grant no client access.
    // Reading before creating a reservation makes concurrent allocation safe.
    for (let attempt = 0; attempt < 10; attempt++) {
      const publicId = existingId ?? generateBorrowerPublicId();
      const reservation = database.collection("borrowerPublicIds").doc(publicId);
      const reserved = await transaction.get(reservation);
      if (reserved.exists && reserved.get("borrowerID") !== borrowerId) {
        if (existingId) throw new Error("This public reference is already reserved for a different borrower.");
        continue;
      }

      // All reads precede writes. Firestore retries if these documents change.
      if (!reserved.exists) transaction.create(reservation, { borrowerID: borrowerId });
      if (!profileId) transaction.update(borrowerProfile, { borrowerPublicId: publicId });
      if (!applicationPublicId) transaction.update(application, { borrowerPublicId: publicId });
      return { publicId, changed: !profileId || !applicationPublicId || !reserved.exists };
    }
    throw new Error("Could not allocate an unused borrower reference. Restart the listener to try again.");
  });

  if (result?.changed) console.log("Borrower public reference ready:", result.publicId, application.path);
}

function readLoanDetails(loan: DocumentData) {
  const { principalEuro, mortgageTermYears, "APR(%)": aprPercent } =
    loan.financialDetails ?? {};
  const aprBasisPoints = typeof aprPercent === "number" ? Math.round(aprPercent * 100) : NaN;
  const borrowerPublicId = loan.borrowerPublicId;

  if (
    !Number.isSafeInteger(principalEuro) || principalEuro <= 0 ||
    !Number.isSafeInteger(aprBasisPoints) || aprPercent < 0 ||
    !Number.isSafeInteger(mortgageTermYears) || mortgageTermYears <= 0 ||
    !Number.isSafeInteger(mortgageTermYears * 12) ||
    typeof borrowerPublicId !== "string" || !borrowerPublicId.trim()
  ) {
    throw new Error("Check principalEuro, APR(%), mortgageTermYears and borrowerPublicId.");
  }

  return [BigInt(principalEuro), BigInt(aprBasisPoints), BigInt(mortgageTermYears) * 12n, borrowerPublicId] as const;
}

async function claimApproval() {
  return database.runTransaction(async (transaction) => {
    const loan = (await transaction.get(application)).data();
    // Older confirmed examples remain intact; no retrospective audits are fabricated.
    if (!loan || loan.loanNoteTransactionHash || loan.status === approvedStatus) return;

    const requester = loan.approvalRequestedBy;
    const requestedAt = loan.approvalRequestedAt;
    if (typeof requester !== "string" || !requester || requester.includes("/") ||
        !(requestedAt instanceof Timestamp)) return;

    const ledger = loan.approvalLedger;
    if (ledger?.state === "processing" || ledger?.state === "failed") {
      console.warn(`${application.path} has a ${ledger.state} attempt. Inspect the saved ledger error and transactions before retrying.`);
      return;
    }
    const profile = await transaction.get(database.collection("users").doc(requester));
    if (profile.get("role") !== "Underwriter") {
      throw new Error(`Approval requires an Underwriter profile at users/${requester}.`);
    }
    const details = readLoanDetails(loan);
    const time = savedTime(requestedAt);

    if (ledger) {
      if (ledger.state !== "submitted" || ledger.contractAddress !== registry.address ||
          ledger.auditContractAddress !== auditRegistry.address || ledger.chainId !== chainId ||
          !/^0x[0-9a-fA-F]{64}$/.test(ledger.transactionHash) || ledger.requester !== requester ||
          !(ledger.requestedAt instanceof Timestamp) || !requestedAt.isEqual(ledger.requestedAt)) {
        throw new Error("The saved attempt does not match this request, chain and contracts. Legacy attempts without an audit snapshot need manual review.");
      }
      const audit = readFrozenAudit(ledger.auditPayload, ledger.auditHash, application.id);
      assertFrozenContext(audit, requester, time, details);
      return { details, audit, transactionHash: ledger.transactionHash as Hex };
    }

    // Capture the reviewed memo, valuation, human decision and loan terms in
    // this transaction, before submitting either blockchain transaction.
    const audit = prepareApprovalAudit(application.id, loan, requester, time, details);
    transaction.update(application, {
      approvalLedger: {
        state: "processing", requester, requestedAt,
        contractAddress: registry.address,
        auditContractAddress: auditRegistry.address,
        chainId,
        auditState: "prepared",
        auditPayload: audit.payload,
        auditHash: audit.hash,
      },
    });
    return { details, audit };
  });
}

async function processApproval() {
  const approval = await claimApproval();
  if (!approval) return;
  const [principal, apr, months, borrower] = approval.details;
  let transactionHash = approval.transactionHash;

  try {
    if (!transactionHash) {
      const [existingPrincipal] = await readLoanNote(application.id);
      if (existingPrincipal !== 0n) {
        throw new Error("A loan note already exists. Recover its original transaction before retrying; no duplicate was sent.");
      }
      transactionHash = await registry.write.createLoanNote([
        application.id, principal, apr, months, borrower,
      ]);
      console.log("Hardhat approval transaction:", transactionHash);
      await application.update({
        "approvalLedger.state": "submitted",
        "approvalLedger.transactionHash": transactionHash,
      });
    }
    const receipt = await client.waitForTransactionReceipt({ hash: transactionHash });
    if (receipt.status !== "success") {
      await application.update({ "approvalLedger.state": "failed" });
      throw new Error("Hardhat rejected the loan-note transaction.");
    }
    const [savedPrincipal, savedApr, savedMonths, savedBorrower] =
      await readLoanNote(application.id);
    if (savedPrincipal !== principal || savedApr !== apr || savedMonths !== months || savedBorrower !== borrower) {
      throw new Error("The loan note on Hardhat does not match the frozen approved loan terms.");
    }

    const auditTransactionHash = await recordFrozenApprovalAudit(
      application.id,
      approval.audit,
      {
        async read() {
          return (await application.get()).get("approvalLedger") ?? {};
        },
        async patch(values) {
          await application.update(Object.fromEntries(
            Object.entries(values).map(([key, value]) => [`approvalLedger.${key}`, value]),
          ));
        },
      },
      {
        readHash: async (reference) => auditRegistry.read.auditHashes([reference]),
        send: async (reference, hash) => auditRegistry.write.recordAudit([reference, hash]),
        async verifyReceipt(hash, reference, expectedHash) {
          const auditReceipt = await client.waitForTransactionReceipt({ hash });
          if (auditReceipt.status !== "success") {
            await application.update({ "approvalLedger.auditState": "failed" });
            throw new Error("Hardhat rejected the audit transaction. The loan note exists, but approval is not complete.");
          }
          const matchingEvent = auditReceipt.logs.some((log) => {
            if (log.address.toLowerCase() !== auditRegistry.address.toLowerCase()) return false;
            try {
              const event = decodeEventLog({
                abi: auditRegistry.abi, data: log.data, topics: log.topics,
                eventName: "AuditRecorded",
              });
              return event.args.applicationRef === reference && event.args.auditHash === expectedHash &&
                event.args.recordedBy.toLowerCase() === wallet.account.address.toLowerCase();
            } catch { return false; }
          });
          if (!matchingEvent) throw new Error("The audit receipt has no matching AuditRecorded event.");
        },
      },
    );

    // Finalise only if the request, frozen audit and approved loan terms are
    // still the same. Do not read a later AI assessment into this audit.
    await database.runTransaction(async (transaction) => {
      const current = (await transaction.get(application)).data();
      const ledger = current?.approvalLedger;
      if (!current || !ledger || ledger.state !== "submitted" ||
          ledger.transactionHash !== transactionHash || ledger.auditState !== "confirmed" ||
          ledger.auditTransactionHash !== auditTransactionHash ||
          ledger.contractAddress !== registry.address || ledger.auditContractAddress !== auditRegistry.address ||
          ledger.chainId !== chainId || current.approvalRequestedBy !== ledger.requester ||
          !(current.approvalRequestedAt instanceof Timestamp) ||
          !(ledger.requestedAt instanceof Timestamp) || !current.approvalRequestedAt.isEqual(ledger.requestedAt)) {
        throw new Error("The saved application or ledger attempt changed before final confirmation.");
      }
      const frozen = readFrozenAudit(ledger.auditPayload, ledger.auditHash, application.id);
      if (frozen.hash !== approval.audit.hash) throw new Error("The audit snapshot changed before confirmation.");
      assertFrozenContext(frozen, ledger.requester, savedTime(ledger.requestedAt), readLoanDetails(current));
      transaction.update(application, {
        status: approvedStatus,
        loanNoteReference: application.id,
        loanNoteContractAddress: registry.address,
        loanNoteTransactionHash: transactionHash,
        loanNoteAuditHash: generateLoanNoteHash(application.id, approval.details).hash,
        lendingAuditHash: frozen.hash,
        loanAuditContractAddress: auditRegistry.address,
        loanAuditTransactionHash: auditTransactionHash,
        "approvalLedger.state": "confirmed",
        "approvalLedger.auditState": "confirmed",
        "approvalLedger.error": null,
      });
    });
    console.log("Saved approved loan note and audit to:", application.path);
    console.log("Loan-note transaction:", transactionHash);
    console.log("Audit transaction:", auditTransactionHash);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    if (transactionHash) console.error("Inspect the saved loan-note and audit transactions before retrying:", transactionHash);
    // Avoid an endless self-triggering loop on an unchanged error.
    const current = (await application.get()).get("approvalLedger");
    if (current?.error !== message) {
      const update: Record<string, unknown> = { "approvalLedger.error": message };
      if (!transactionHash) update["approvalLedger.state"] = "failed";
      await application.update(update);
    }
    throw error;
  }
}

// A serial document poll avoids the SDK Watch stream/backoff race. Only a
// changed document is processed; normal idle polling uses one read per pass.
let stopping = false;
process.once("SIGINT", () => { stopping = true; });
process.once("SIGTERM", () => { stopping = true; });
console.log("Listening for approval requests on:", application.path);
console.log("LoanAudit contract:", auditRegistry.address);
console.log("Checking Firestore every 5 seconds (serial polling; no snapshot stream).");
console.log("Existing saved approval requests will be picked up automatically.");

async function monitorApplication() {
  let handledVersion: string | undefined;
  let lastError: string | undefined;
  while (!stopping) {
    try {
      const snapshot = await application.get();
      if (!snapshot.exists) throw new Error(`Application not found: ${application.path}`);
      const loan = snapshot.data();
      if (loan?.status === approvedStatus && loan.approvalLedger?.state === "confirmed") {
        console.log("Application is confirmed; monitoring finished:", application.path);
        break;
      }
      if (!snapshot.updateTime) throw new Error("Firestore did not return the document update time.");
      const version = `${snapshot.updateTime.seconds}.${snapshot.updateTime.nanoseconds}`;
      if (version !== handledVersion) {
        await ensureBorrowerPublicId();
        await processApproval();
        handledVersion = version;
      }
      lastError = undefined;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      if (message !== lastError) {
        console.error("Could not check or process approval for", application.path, error);
      }
      lastError = message;
    }
    // Wait after the previous read/processing has completed, so transaction
    // receipt waits never overlap another processing pass.
    if (!stopping) await new Promise<void>((resolve) => setTimeout(resolve, 5000));
  }
}

try {
  await monitorApplication();
} finally {
  try {
    await database.terminate();
  } finally {
    await deleteApp(firebase);
  }
}
