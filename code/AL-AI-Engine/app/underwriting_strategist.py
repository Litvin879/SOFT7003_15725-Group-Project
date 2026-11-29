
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

        estimated_value = float(estimated_value_eur)

        income = float(finances["annual_gross_income"])
        existing_debt = float(finances["annual_debt_repayments"])
        loan = float(finances["principal_eur"])
        term = int(finances["mortgage_term_years"])
        interest_rate = float(finances["mortgage_interest_rate_percent"])
        first_time_buyer = bool(finances["first_time_buyer"])

        if income <= 0 or estimated_value <= 0:
            raise ValueError("Income and property valuation must be positive.")

        # Compare the asking price against the estimated property valuation.
        valuation_comparison = {
            "estimated_value_eur": round(estimated_value, 2),
            "asking_price_eur": None,
            "difference_eur": None,
            "difference_percent": None,
            "threshold_percent": 5.0,
            "comparison_status": "ASKING_PRICE_UNAVAILABLE",
            "explanation": (
                "The asking price is unavailable, so a price comparison "
                "cannot be completed."
            ),
        }

        overvaluation = False

        if asking_price is not None:
            difference = asking_price - estimated_value
            difference_percent = difference / estimated_value * 100

            overvaluation = asking_price > estimated_value * 1.05

            if overvaluation:
                comparison_status = "ABOVE_VALUATION_THRESHOLD"
                comparison_explanation = (
                    "The asking price is more than 5% above the "
                    "estimated property valuation."
                )
            elif difference > 0:
                comparison_status = "ABOVE_VALUATION_WITHIN_THRESHOLD"
                comparison_explanation = (
                    "The asking price is above the estimated valuation "
                    "but does not exceed the 5% warning threshold."
                )
            elif difference < 0:
                comparison_status = "BELOW_VALUATION"
                comparison_explanation = (
                    "The asking price is below the estimated valuation."
                )
            else:
                comparison_status = "EQUAL_TO_VALUATION"
                comparison_explanation = (
                    "The asking price matches the estimated valuation."
                )

            valuation_comparison = {
                "estimated_value_eur": round(estimated_value, 2),
                "asking_price_eur": round(asking_price, 2),
                "difference_eur": round(difference, 2),
                "difference_percent": round(difference_percent, 2),
                "threshold_percent": 5.0,
                "comparison_status": comparison_status,
                "explanation": comparison_explanation,
            }

        # Base underwriting calculations.
        ltv = loan / estimated_value * 100

        lti = loan / income
        lti_limit = 4.0 if first_time_buyer else 3.5

        monthly_mortgage = self._monthly_repayment(
            loan, interest_rate, term
        )
        annual_total_debt = existing_debt + monthly_mortgage * 12
        dti = annual_total_debt / income * 100

        decline_reasons = []
        conditional_reasons = []
        supporting_findings = []

        # Record the valuation comparison.
        supporting_findings.append(
            "Valuation comparison: "
            f"{valuation_comparison['comparison_status']}."
        )
        supporting_findings.append(
            valuation_comparison["explanation"]
        )

        if asking_price is not None:
            supporting_findings.append(
                "Asking price is €"
                f"{valuation_comparison['asking_price_eur']:.2f}; "
                "estimated valuation is €"
                f"{valuation_comparison['estimated_value_eur']:.2f}; "
                "difference is €"
                f"{valuation_comparison['difference_eur']:.2f} "
                f"({valuation_comparison['difference_percent']}%)."
            )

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

        # Incorporate the Affordability Agent's actual output.
        affordability_data_available = (
            affordability_result is not None
        )
        affordability_status = None
        affordability_dti = None

        if affordability_data_available:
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
                    "Affordability Agent existing-debt DTI "
                    f"(before the proposed mortgage): {affordability_dti}%."
                )
            else:
                supporting_findings.append(
                    "The Affordability Agent did not provide an existing-"
                    "debt DTI figure."
                )
        else:
            supporting_findings.append(
                "Affordability Agent results were unavailable."
            )

        # The underwriting DTI includes existing debt and the proposed
        # mortgage. It is intentionally calculated independently here.
        supporting_findings.append(
            "Underwriting DTI including the proposed mortgage: "
            f"{round(dti, 2)}%."
        )

        # Incorporate the Market & Macro Agent's stress-test findings.
        interest_rate_scenarios = []
        property_market_scenario = None

        if market_macro_result is not None:
            market_verdict = market_macro_result.get(
                "verdict", "UNKNOWN"
            )
            stressed_dti = market_macro_result.get(
                "stressed_dti_percent"
            )

            supporting_findings.append(
                f"Market & Macro +200bps stress-test result: "
                f"{market_verdict}."
            )

            if stressed_dti is not None:
                supporting_findings.append(
                    f"DTI under the +200bps interest-rate scenario: "
                    f"{stressed_dti}%."
                )

            # Include all interest-rate scenarios in the assessment.
            interest_rate_scenarios = market_macro_result.get(
                "interest_rate_scenarios", []
            )

            for scenario in interest_rate_scenarios:
                shock = scenario.get("shock_basis_points")
                scenario_dti = scenario.get("stressed_dti_percent")
                scenario_verdict = scenario.get("verdict", "UNKNOWN")

                supporting_findings.append(
                    f"+{shock}bps interest-rate scenario: "
                    f"DTI {scenario_dti}%, result {scenario_verdict}."
                )

            if market_verdict == "FAIL":
                conditional_reasons.append(
                    "The Market & Macro Agent's +200bps interest-rate "
                    "stress test exceeds the prototype DTI threshold."
                )

            # A 15% property-value fall that pushes LTV above 90%
            # triggers a decline recommendation.
            property_market_scenario = market_macro_result.get(
                "property_market_scenario"
            )

            if property_market_scenario is not None:
                stressed_ltv = property_market_scenario.get(
                    "stressed_ltv_percent"
                )
                property_verdict = property_market_scenario.get(
                    "verdict", "UNKNOWN"
                )

                supporting_findings.append(
                    "Property market downturn scenario: property value "
                    "reduced by "
                    f"{property_market_scenario.get('property_value_reduction_percent')}%; "
                    f"stressed LTV is {stressed_ltv}%."
                )

                if property_verdict == "FAIL" or (
                    stressed_ltv is not None and stressed_ltv > 90
                ):
                    decline_reasons.append(
                        "The 15% property-value downturn scenario pushes "
                        "LTV above 90%."
                    )

        # Determine the underwriting recommendation.
        if decline_reasons:
            recommendation = "DECLINE"
            risk_tier = "HIGH"
            reasoning = (
                decline_reasons
                + conditional_reasons
                + supporting_findings
            )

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

        # Map the underwriting recommendation to the agreed memo values.
        memo_recommendation_mapping = {
            "APPROVE": "RECOMMEND",
            "CONDITIONALLY_APPROVE": "REFER",
            "DECLINE": "DECLINE",
        }

        memo_recommendation = memo_recommendation_mapping[recommendation]

        # Build a structured memo from the actual underwriting findings.
        if memo_recommendation == "RECOMMEND":
            memo_reasons = [
                "None of the prototype warning thresholds were triggered."
            ] + supporting_findings
            memo_conditions = []
            memo_summary = (
                "The AI assessment recommends proceeding based on the "
                "indicative underwriting checks. This is not a final "
                "lending decision."
            )

        elif memo_recommendation == "REFER":
            memo_reasons = supporting_findings
            memo_conditions = conditional_reasons
            memo_summary = (
                "The AI assessment refers this application for further "
                "underwriter review because one or more warning conditions "
                "were identified. This is not a final lending decision."
            )

        else:
            memo_reasons = decline_reasons + supporting_findings
            memo_conditions = conditional_reasons
            memo_summary = (
                "The AI assessment recommends declining this application "
                "because one or more prototype underwriting thresholds "
                "were exceeded. This is not a final lending decision."
            )

        final_credit_memo = {
            "schemaVersion": 1,
            "summary": memo_summary,
            "recommendation": memo_recommendation,
            "reasons": memo_reasons,
            "conditions": memo_conditions,
        }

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
            "valuation_comparison": valuation_comparison,
            "reasoning": reasoning,
            "supporting_findings": supporting_findings,
            "interest_rate_scenarios": interest_rate_scenarios,
            "property_market_scenario": property_market_scenario,
            "affordability_data_available": (
                affordability_data_available
            ),
            "affordability_agent_status": affordability_status,
            "affordability_agent_dti_percent": affordability_dti,
            "market_macro_verdict": (
                market_macro_result.get("verdict")
                if market_macro_result is not None
                else None
            ),
            "finalCreditMemo": final_credit_memo,
            "assessment_type": "INDICATIVE_DEMO_ONLY",
            "is_lending_decision": False,
        }
