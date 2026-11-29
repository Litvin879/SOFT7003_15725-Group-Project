
"""FastAPI entry point for the Irish Property Valuation prototype."""

import os
import logging
from datetime import datetime, timezone
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import (
    BaseModel,
    Field,
    ValidationError,
    field_validator,
)

from app.agents import AssessmentCoordinator
from app.firebase_config import get_firestore_client

load_dotenv()

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Irish Property Valuation & Affordability API",
    description=(
        "Academic prototype using deterministic Python agents and Firebase "
        "Firestore. The valuation is a demo placeholder, not a market valuation."
    ),
    version="3.1.0",
)

coordinator = AssessmentCoordinator()


class PropertyDetails(BaseModel):
    town: str = Field(min_length=1, max_length=100)
    county: str = Field(min_length=1, max_length=100)
    bedrooms: int = Field(ge=1, le=20)

    property_type: Literal[
        "detached_house",
        "semi_detached_house",
        "semi_detached",
        "terraced_house",
        "apartment",
        "bungalow",
    ] = Field(alias="propertyType")

    ber_rating: str = Field(
        alias="berRating",
        min_length=1,
        max_length=10,
    )

    floor_area_sqm: float = Field(
        alias="floorAreaSqm",
        gt=0,
    )

    asking_price_eur: float | None = Field(
        default=None,
        alias="askingPriceEuro",
        gt=0,
    )

    @field_validator("ber_rating")
    @classmethod
    def normalize_ber(cls, value: str) -> str:
        return value.strip().upper()


class FinancialDetails(BaseModel):
    annual_gross_income: float = Field(
        alias="annualIncome",
        gt=0,
    )

    monthly_debt_repayments: float = Field(
        alias="monthlyDebtRepayments",
        ge=0,
    )

    deposit_eur: float = Field(
        alias="depositEuro",
        ge=0,
    )

    mortgage_term_years: int = Field(
        alias="mortgageTermYears",
        ge=1,
        le=40,
    )

    # Missing principal is calculated by the coordinator
    # using the demonstration valuation and deposit.
    principal_eur: float | None = Field(
        default=None,
        alias="principalEuro",
        gt=0,
    )

    # Demonstration default, not a verified applicant APR.
    mortgage_interest_rate_percent: float = Field(
        default=4.1,
        alias="APR(%)",
        ge=0,
        le=30,
    )

    first_time_buyer: bool = Field(
        default=False,
        alias="firstTimeBuyer",
    )


class AssessmentRequest(BaseModel):
    application_id: str = Field(
        min_length=1,
        max_length=100,
    )

    @field_validator("application_id")
    @classmethod
    def validate_application_id(cls, value: str) -> str:
        value = value.strip()

        if not value or "/" in value:
            raise ValueError(
                "Invalid Firestore application document ID"
            )

        return value


@app.get("/health")
def health():
    return {
        "status": "ok",
        "openai_required": False,
        "storage": "Firebase Firestore",
        "collection": os.getenv(
            "FIRESTORE_COLLECTION",
            "application",
        ),
        "agents": "four deterministic Python agents",
    }


@app.post("/applications/assess")
def assess_application(request: AssessmentRequest):
    """Assess an application and save its result and audit history."""

    try:
        db = get_firestore_client()

        collection = os.getenv(
            "FIRESTORE_COLLECTION",
            "application",
        )

        document_ref = (
            db.collection(collection)
            .document(request.application_id)
        )

        snapshot = document_ref.get()

    except Exception as exc:
        logger.exception("Firebase application read failed")

        raise HTTPException(
            status_code=503,
            detail="Could not connect to Firebase. Check the server logs.",
        ) from exc

    if not snapshot.exists:
        raise HTTPException(
            status_code=404,
            detail="Application document not found in Firestore.",
        )

    document = snapshot.to_dict() or {}

    try:
        property_details = PropertyDetails.model_validate(
            document.get("propertyDetails", {})
        )

        financial_details = FinancialDetails.model_validate(
            document.get("financialDetails", {})
        )

    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    "The Firestore application is missing required fields "
                    "or contains invalid data."
                ),
                "errors": exc.errors(),
            },
        ) from exc

    property_data = property_details.model_dump()

    property_data["location"] = (
        f"{property_data['town']}, "
        f"County {property_data['county']}"
    )

    finance_data = financial_details.model_dump()

    # Track whether APR was supplied in the original application.
    finance_data["_mortgage_interest_rate_is_demo_assumption"] = (
        "mortgage_interest_rate_percent"
        not in financial_details.model_fields_set
    )

    finance_data["annual_debt_repayments"] = (
        finance_data["monthly_debt_repayments"] * 12
    )

    try:
        assessment = coordinator.run(
            property_data,
            finance_data,
        )

    except (ValueError, KeyError, TypeError) as exc:
        logger.exception("AI assessment input error")

        raise HTTPException(
            status_code=422,
            detail=f"Could not calculate assessment: {str(exc)}",
        ) from exc

    assessment_date = datetime.now(timezone.utc).isoformat()

    ai_assessment = {
        **assessment,
        "assessmentDate": assessment_date,
    }

    # Exclude internal processing flags from the stored input snapshot.
    audit_financial_data = {
        key: value
        for key, value in finance_data.items()
        if not key.startswith("_")
    }

    # Create a new audit document for every assessment.
    audit_ref = (
        document_ref
        .collection("assessmentAudit")
        .document()
    )

    audit_record = {
        "recordType": "assessment_audit",
        "schemaVersion": 1,
        "applicationId": request.application_id,
        "assessmentDate": assessment_date,
        "inputSnapshot": {
            # Original application values as read from Firestore.
            "propertyDetails": document.get("propertyDetails", {}),
            "financialDetails": document.get("financialDetails", {}),

            # Normalized values actually passed to the agents.
            "normalizedPropertyDetails": property_data,
            "normalizedFinancialDetails": audit_financial_data,
        },
        # Includes affordability, market stress and underwriting results.
        "assessmentSnapshot": ai_assessment,
        "status": "AI Deliberated",
    }

    try:
        # Save the audit record and update the latest assessment together.
        batch = db.batch()

        batch.set(audit_ref, audit_record)

        batch.update(
            document_ref,
            {
                "aiAssessment": ai_assessment,
                "status": "AI Deliberated",
            },
        )

        batch.commit()

    except Exception as exc:
        logger.exception(
            "Firebase assessment and audit history save failed"
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "Assessment calculated, but saving the assessment "
                "and audit history to Firebase failed."
            ),
        ) from exc

    return {
        "application_id": request.application_id,
        "aiAssessment": ai_assessment,
        "audit_record_id": audit_ref.id,
        "saved_to_firebase": True,
    }


@app.get("/applications/{application_id}")
def get_application(application_id: str):
    """Retrieve an application document from Firestore."""

    try:
        db = get_firestore_client()

        collection = os.getenv(
            "FIRESTORE_COLLECTION",
            "application",
        )

        snapshot = (
            db.collection(collection)
            .document(application_id)
            .get()
        )

    except Exception as exc:
        logger.exception("Firebase application read failed")

        raise HTTPException(
            status_code=503,
            detail="Could not retrieve the application from Firebase.",
        ) from exc

    if not snapshot.exists:
        raise HTTPException(
            status_code=404,
            detail="Application not found.",
        )

    return snapshot.to_dict()


@app.get("/applications/{application_id}/assessment-audit")
def get_assessment_audit(application_id: str):
    """Retrieve the historical assessment audit records for an application."""

    application_id = application_id.strip()

    if not application_id or "/" in application_id:
        raise HTTPException(
            status_code=400,
            detail="Invalid Firestore application document ID.",
        )

    try:
        db = get_firestore_client()

        collection = os.getenv(
            "FIRESTORE_COLLECTION",
            "application",
        )

        document_ref = (
            db.collection(collection)
            .document(application_id)
        )

        application_snapshot = document_ref.get()

        if not application_snapshot.exists:
            raise HTTPException(
                status_code=404,
                detail="Application not found.",
            )

        audit_documents = (
            document_ref
            .collection("assessmentAudit")
            .stream()
        )

        audit_records = []

        for audit_document in audit_documents:
            record = audit_document.to_dict() or {}
            record["audit_record_id"] = audit_document.id
            audit_records.append(record)

        # Newest assessment first.
        audit_records.sort(
            key=lambda record: record.get("assessmentDate", ""),
            reverse=True,
        )

        return {
            "application_id": application_id,
            "total_records": len(audit_records),
            "audit_records": audit_records,
        }

    except HTTPException:
        raise

    except Exception as exc:
        logger.exception("Firebase assessment audit retrieval failed")

        raise HTTPException(
            status_code=503,
            detail="Could not retrieve assessment audit history from Firebase.",
        ) from exc
