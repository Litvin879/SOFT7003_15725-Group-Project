
"""Rule-based underwriting assessment for the academic prototype."""


class UnderwritingStrategist:
    """Applies the project's indicative underwriting rules."""

    @staticmethod
    def _monthly_repayment(principal, annual_rate_percent, term_years):
        if principal <= 0 or term_years <= 0:
            raise ValueError("Loan amount and mortgage term must be positive.")

        monthly_rate = annual_rate_percent / 100 / 12
        months = term_years * 12

        if monthly_rate == 0:
            return principal / months

        return (
            principal * monthly_rate
            / (1 - (1 + monthly_rate) ** -months)
        )

    def run(
        self,
        property_details,
        finances,
        estimated_value_eur,
        affordability_result=None,
        market_macro_result=None,
    ):
        # Asking price is optional because it may be absent from Firestore.
        asking_price = property_details.get("asking_price_eur")
        if asking_price is not None:
            asking_price = float(asking_price)

        income = float(finances["annual_gross_income"])
        existing_debt = float(finances["annual_debt_repayments"])
        loan = float(finances["principal_eur"])
        term = int(finances["mortgage_term_years"])
        interest_rate = float(finances["mortgage_interest_rate_percent"])
        first_time_buyer = bool(finances["first_time_buyer"])

        if income <= 0 or estimated_value_eur <= 0:
            raise ValueError("Income and property valuation must be positive.")

        # LTV uses the estimated property valuation.
        ltv = loan / estimated_value_eur * 100

        # Loan-to-income limit depends on first-time buyer status.
        lti = loan / income
        lti_limit = 4.0 if first_time_buyer else 3.5

        # Include the new mortgage repayment in DTI.
        monthly_mortgage = self._monthly_repayment(
            loan, interest_rate, term
        )
        annual_total_debt = existing_debt + monthly_mortgage * 12
        dti = annual_total_debt / income * 100

        # Check whether the asking price is more than 5% above valuation.
        overvaluation = (
            asking_price is not None
            and asking_price > estimated_value_eur * 1.05
        )

        decline_reasons = []
        conditional_reasons = []
        supporting_findings = []

        if asking_price is None:
            conditional_reasons.append(
                "Asking price unavailable; overvaluation check was skipped."
            )

        # Existing underwriting decline rules.
        if ltv > 90:
            decline_reasons.append("LTV exceeds 90%.")

        if lti > lti_limit:
            decline_reasons.append(
                f"Loan-to-income exceeds {lti_limit}x."
            )

        if dti > 40:
            decline_reasons.append(
                "DTI including the mortgage exceeds 40%."
            )

        # Existing conditional recommendation rules.
        if 80 <= ltv <= 90:
            conditional_reasons.append(
                "LTV is between 80% and 90%."
            )

        if 35 <= dti <= 40:
            conditional_reasons.append(
                "DTI is between 35% and 40%."
            )

        if overvaluation:
            conditional_reasons.append(
                "Asking price is more than 5% above the valuation."
            )

        # Incorporate the Affordability Agent's findings.
        if affordability_result is not None:
            affordability_status = affordability_result.get(
                "assessment_status", "UNKNOWN"
            )
            affordability_dti = affordability_result.get(
                "debt_to_income_percent"
            )

            supporting_findings.append(
                f"Affordability Agent status: {affordability_status}."
            )

            if affordability_dti is not None:
                supporting_findings.append(
                    "Existing-debt DTI before the proposed mortgage: "
                    f"{affordability_dti}%."
                )

        # Incorporate the Market & Macro Agent's stress-test findings.
        if market_macro_result is not None:
            market_verdict = market_macro_result.get(
                "verdict", "UNKNOWN"
            )
            stressed_dti = market_macro_result.get(
                "stressed_dti_percent"
            )

            supporting_findings.append(
                f"Market & Macro stress-test result: {market_verdict}."
            )

            if stressed_dti is not None:
                supporting_findings.append(
                    f"DTI under the stressed interest rate: {stressed_dti}%."
                )

            if market_verdict == "FAIL":
                conditional_reasons.append(
                    "The Market & Macro Agent's interest-rate stress test "
                    "exceeds the prototype DTI threshold."
                )

        # Determine the recommendation.
        if decline_reasons:
            recommendation = "DECLINE"
            risk_tier = "HIGH"
            reasoning = decline_reasons + supporting_findings

        elif conditional_reasons:
            recommendation = "CONDITIONALLY_APPROVE"
            risk_tier = "MEDIUM"
            reasoning = conditional_reasons + supporting_findings

        else:
            recommendation = "APPROVE"
            risk_tier = "LOW"
            reasoning = [
                "None of the prototype warning thresholds were triggered."
            ] + supporting_findings

        return {
            "recommendation": recommendation,
            "riskTier": risk_tier,
            "risk_tier": risk_tier,
            "ltv_percent": round(ltv, 2),
            "loan_to_income_multiple": round(lti, 2),
            "dti_percent": round(dti, 2),
            "monthly_mortgage_repayment_eur": round(
                monthly_mortgage, 2
            ),
            "reasoning": reasoning,
            "supporting_findings": supporting_findings,
            "affordability_agent_status": (
                affordability_result.get("assessment_status")
                if affordability_result is not None
                else None
            ),
            "market_macro_verdict": (
                market_macro_result.get("verdict")
                if market_macro_result is not None
                else None
            ),
            "assessment_type": "INDICATIVE_DEMO_ONLY",
            "is_lending_decision": False,
        }
