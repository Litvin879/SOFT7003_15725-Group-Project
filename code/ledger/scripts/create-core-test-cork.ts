import { applicationDefault, initializeApp, deleteApp } from "firebase-admin/app";
import { getFirestore, FieldValue } from "firebase-admin/firestore";

const projectId = process.env.AL_FIREBASE_PROJECT_ID;
if (!projectId) throw new Error("Set AL_FIREBASE_PROJECT_ID.");

const app = initializeApp({
  projectId,
  credential: applicationDefault(),
});
const db = getFirestore(app);

try {
  const borrowerID = "1QJTKvWAH7U5N4C8sgPQmlK6EBj1";
  const profile = await db.collection("users").doc(borrowerID).get();

  if (!profile.exists || profile.get("role") !== "Borrower") {
    throw new Error("The test borrower needs an existing Borrower profile.");
  }

  const application = db.collection("application").doc();

  // Demo inputs for a new backend integration test.
  await application.create({
    borrowerID,
    brokerID: "TdbL3FXALkVMm7wlIat0VOAMOf73",
    status: "Applied",
    createdAt: FieldValue.serverTimestamp(),
    financialDetails: {
      annualIncome: 100000,
      depositEuro: 35000,
      monthlyDebtRepayments: 0,
      mortgageTermYears: 20,
      principalEuro: 254000,
      "APR(%)": 4.25,
      mortgageInterestRatePercent: 4.25,
      firstTimeBuyer: true,
    },
    propertyDetails: {
      county: "Cork",
      town: "Dromahane",
      bedrooms: 6,
      propertyType: "detached_house",
      berRating: "B1",
      floorAreaSqm: 130,
      askingPriceEuro: 300000,
    },
  });

  console.log("Created test application:", application.id);
  console.log("Firestore path:", application.path);
} finally {
  try {
    await db.terminate();
  } finally {
    await deleteApp(app);
  }
}
