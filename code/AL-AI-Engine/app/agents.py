
"""Coordinates the four agents in the academic prototype."""

from dataclasses import dataclass
from typing import Any

from .market_macro_agent import MarketMacroAgent
from .underwriting_strategist import UnderwritingStrategist


@dataclass
class ValuationResult:
    estimated_value_eur: float
    valuation_status: str
    explanation: str
    is_demo_estimate: bool


class PropertyValuationAgent:
    """Temporary demonstration agent; not a real property valuation."""

    def run(self, property_details: dict[str, Any]) -> ValuationResult:
        return ValuationResult(
            estimated_value_eur=250000.0,
            valuation_status="DEMO_ONLY",
            explanation=(
                "A fixed demonstration value is being returned. It is not "
                "based on comparable sales, a trained model, or a "
                "professional valuation."
            ),
            is_demo_estimate=True,
        )


class AffordabilityAgent:
    """Calculates basic affordability indicators."""

    def run(self, finances: dict[str, Any]) -> dict[str, Any]:
        annual_income = float(finances["annual_gross_income"])
        annual_debt = float(finances["annual_debt_repayments"])

        if annual_income <= 0:
            raise ValueError("Annual income must be greater than zero.")

        dti = (annual_debt / annual_income) * 100.0

        return {
            "annual_gross_income_eur": round(annual_income, 2),
            "annual_debt_repayments_eur": round(annual_debt, 2),
            "monthly_gross_income_eur": round(annual_income / 12.0, 2),
            "monthly_debt_repayments_eur": round(annual_debt / 12.0, 2),
            "debt_to_income_percent": round(dti, 2),
            "deposit_eur": round(float(finances["deposit_eur"]), 2),
            "mortgage_term_years": int(finances["mortgage_term_years"]),
            "assessment_status": "CALCULATED_NOT_APPROVED",
            "notice": (
                "This is an indicative calculation only. It is not a "
                "mortgage offer, credit decision, or lending approval."
            ),
        }


class AssessmentCoordinator:
    """Runs all four agents and combines their outputs."""

    def __init__(self) -> None:
        self.valuation_agent = PropertyValuationAgent()
        self.affordability_agent = AffordabilityAgent()
        self.market_macro_agent = MarketMacroAgent()
        self.underwriting_agent = UnderwritingStrategist()

    def run(
        self,
        property_details: dict[str, Any],
        finances: dict[str, Any],
    ) -> dict[str, Any]:

        # Run the valuation agent first.
        valuation = self.valuation_agent.run(property_details)

        # Work on a copy so the original input is not modified.
        finances = dict(finances)

        demo_assumptions = {}

        # Calculate a demonstration mortgage principal if missing.
        if finances.get("principal_eur") is None:
            deposit = float(finances["deposit_eur"])

            calculated_principal = (
                valuation.estimated_value_eur - deposit
            )

            if calculated_principal <= 0:
                raise ValueError(
                    "The deposit must be lower than the demonstration "
                    "property valuation to calculate a mortgage principal."
                )

            finances["principal_eur"] = calculated_principal

            demo_assumptions["principal_eur"] = {
                "value": round(calculated_principal, 2),
                "source": "Calculated from demo valuation minus deposit",
                "is_demo_assumption": True,
            }
        else:
            demo_assumptions["principal_eur"] = {
                "value": round(float(finances["principal_eur"]), 2),
                "source": "Firestore application data",
                "is_demo_assumption": False,
            }

        # Record whether the interest rate was supplied or assumed.
        if (
            finances.get("_mortgage_interest_rate_is_demo_assumption", False)
            or finances.get("mortgage_interest_rate_percent") is None
        ):
            if finances.get("mortgage_interest_rate_percent") is None:
                finances["mortgage_interest_rate_percent"] = 4.1

            demo_assumptions["interest_rate_percent"] = {
                "value": float(finances["mortgage_interest_rate_percent"]),
                "source": "Default demonstration interest rate",
                "is_demo_assumption": True,
            }
        else:
            demo_assumptions["interest_rate_percent"] = {
                "value": float(finances["mortgage_interest_rate_percent"]),
                "source": "Firestore application data",
                "is_demo_assumption": False,
            }

        # Run the Affordability and Market & Macro Agents.
        affordability = self.affordability_agent.run(finances)
        market_macro = self.market_macro_agent.run(finances)

        # Pass both agents' results into the Underwriting Strategist.
        underwriting = self.underwriting_agent.run(
            property_details=property_details,
            finances=finances,
            estimated_value_eur=valuation.estimated_value_eur,
            affordability_result=affordability,
            market_macro_result=market_macro,
        )

        agents = [
            {
                "agentName": "Property Valuation Agent",
                "verdict": valuation.valuation_status,
                "reasoning": valuation.explanation,
            },
            {
                "agentName": "Affordability Agent",
                "verdict": affordability["assessment_status"],
                "reasoning": affordability["notice"],
            },
            {
                "agentName": "Market & Macro Agent",
                "verdict": market_macro["verdict"],
                "reasoning": market_macro["reasoning"],
            },
            {
                "agentName": "Underwriting Strategist",
                "verdict": underwriting["recommendation"],
                "reasoning": underwriting["reasoning"],
            },
        ]

        return {
            "valuation": {
                "estimated_value_eur": valuation.estimated_value_eur,
                "valuation_status": valuation.valuation_status,
                "explanation": valuation.explanation,
                "is_demo_estimate": valuation.is_demo_estimate,
            },
            "affordability": affordability,
            "marketMacro": market_macro,
            "underwriting": underwriting,
            "recommendation": underwriting["recommendation"],
            "riskTier": underwriting["riskTier"],
            "demo_assumptions": demo_assumptions,
            "agents": agents,
        }
