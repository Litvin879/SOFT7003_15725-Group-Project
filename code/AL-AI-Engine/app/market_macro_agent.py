
"""Mortgage interest-rate and property-market stress testing."""

import csv
import io
from datetime import datetime
from urllib.request import Request, urlopen


class MarketMacroAgent:
    """Runs mortgage stress scenarios and retrieves Irish market data."""

    DATA_URL = (
        "https://opendata.centralbank.ie/dataset/"
        "dadd792b-87d1-4b9e-9ce9-8fa6e81a3378/resource/"
        "fc4dddc5-c36d-4de0-9605-076d765a0efa/download/b.2.1.csv"
    )

    SERIES_CODE = "M:IE:B:A2C:A:R:A:2250:EUR:N"

    def _fetch_latest_mortgage_rate(self):
        """Retrieve the latest valid Central Bank mortgage-rate observation."""

        try:
            request = Request(
                self.DATA_URL,
                headers={
                    "User-Agent": "AL-AI-Engine/1.0",
                    "Accept": "text/csv",
                },
            )

            with urlopen(request, timeout=15) as response:
                csv_content = response.read().decode("utf-8-sig")

            reader = csv.DictReader(io.StringIO(csv_content))
            observations = []

            for row in reader:
                if row.get("GesmesCode") != self.SERIES_CODE:
                    continue

                observation = row.get("Observation", "").strip()
                reporting_date = row.get("ReportingDate", "").strip()

                if not observation or observation.upper() == "NA":
                    continue

                try:
                    rate = float(observation)
                    date = datetime.strptime(
                        reporting_date, "%d/%m/%Y"
                    ).date()
                except (ValueError, TypeError):
                    continue

                observations.append((date, rate))

            if not observations:
                return {
                    "status": "UNAVAILABLE",
                    "reason": (
                        "The Central Bank dataset contained no valid "
                        "observations for the selected mortgage-rate series."
                    ),
                    "source": self.DATA_URL,
                    "series_code": self.SERIES_CODE,
                }

            latest_date, latest_rate = max(
                observations, key=lambda item: item[0]
            )

            return {
                "status": "AVAILABLE",
                "rate_percent": round(latest_rate, 4),
                "observation_date": latest_date.isoformat(),
                "series": "New loans for house purchases",
                "measure": (
                    "Annualised agreed rate (AAR) / "
                    "Narrowly defined effective rate (NDER)"
                ),
                "frequency": "Monthly",
                "units": "%",
                "source": self.DATA_URL,
                "series_code": self.SERIES_CODE,
            }

        except Exception as exc:
            return {
                "status": "UNAVAILABLE",
                "reason": (
                    "The Central Bank of Ireland data could not be "
                    f"retrieved: {type(exc).__name__}."
                ),
                "source": self.DATA_URL,
                "series_code": self.SERIES_CODE,
            }

    @staticmethod
    def _monthly_repayment(principal, rate_percent, term_years):
        monthly_rate = rate_percent / 100 / 12
        months = term_years * 12

        if monthly_rate == 0:
            return principal / months

        return (
            principal * monthly_rate
            / (1 - (1 + monthly_rate) ** -months)
        )

    def run(self, finances, estimated_value_eur=None):
        principal = float(finances["principal_eur"])
        income = float(finances["annual_gross_income"])
        existing_debt = float(finances["annual_debt_repayments"])
        term = int(finances["mortgage_term_years"])
        current_rate = float(
            finances["mortgage_interest_rate_percent"]
        )

        if income <= 0:
            raise ValueError("Annual income must be greater than zero.")

        if principal <= 0 or term <= 0:
            raise ValueError(
                "Loan amount and mortgage term must be positive."
            )

        if current_rate < 0:
            raise ValueError(
                "Mortgage interest rate cannot be negative."
            )

        if estimated_value_eur is not None:
            estimated_value_eur = float(estimated_value_eur)
            if estimated_value_eur <= 0:
                raise ValueError(
                    "Estimated property value must be positive."
                )

        market_data = self._fetch_latest_mortgage_rate()

        current_monthly = self._monthly_repayment(
            principal, current_rate, term
        )

        current_dti = (
            (existing_debt + current_monthly * 12) / income
        ) * 100

        # Test +100, +200 and +300 basis-point interest-rate shocks.
        interest_rate_scenarios = []

        for shock_basis_points in (100, 200, 300):
            shock_percentage_points = shock_basis_points / 100
            stressed_rate = current_rate + shock_percentage_points

            stressed_monthly = self._monthly_repayment(
                principal, stressed_rate, term
            )

            stressed_dti = (
                (existing_debt + stressed_monthly * 12) / income
            ) * 100

            interest_rate_scenarios.append({
                "shock_basis_points": shock_basis_points,
                "shock_percentage_points": shock_percentage_points,
                "stressed_interest_rate_percent": round(
                    stressed_rate, 2
                ),
                "stressed_monthly_mortgage_eur": round(
                    stressed_monthly, 2
                ),
                "stressed_dti_percent": round(stressed_dti, 2),
                "verdict": (
                    "PASS" if stressed_dti < 40 else "FAIL"
                ),
                "dti_threshold_percent": 40,
            })

        # Preserve the original +200 basis-point result fields.
        two_percent_scenario = interest_rate_scenarios[1]

        # Test a 15% reduction in estimated property value.
        property_market_scenario = None

        if estimated_value_eur is not None:
            stressed_property_value = estimated_value_eur * 0.85

            base_ltv = principal / estimated_value_eur * 100
            stressed_ltv = (
                principal / stressed_property_value * 100
            )

            property_market_scenario = {
                "scenario": "PROPERTY_VALUE_DOWN_15_PERCENT",
                "base_property_value_eur": round(
                    estimated_value_eur, 2
                ),
                "property_value_reduction_percent": 15,
                "stressed_property_value_eur": round(
                    stressed_property_value, 2
                ),
                "loan_amount_eur": round(principal, 2),
                "base_ltv_percent": round(base_ltv, 2),
                "stressed_ltv_percent": round(stressed_ltv, 2),
                "ltv_threshold_percent": 90,
                "verdict": (
                    "FAIL" if stressed_ltv > 90 else "PASS"
                ),
            }

        # Keep the existing +200 basis-point verdict for compatibility.
        verdict = two_percent_scenario["verdict"]
        stressed_dti = two_percent_scenario["stressed_dti_percent"]
        stressed_rate = two_percent_scenario[
            "stressed_interest_rate_percent"
        ]
        stressed_monthly = two_percent_scenario[
            "stressed_monthly_mortgage_eur"
        ]

        reasoning = (
            "DTI remains below 40% after a 2-percentage-point "
            "interest-rate increase."
            if verdict == "PASS"
            else "DTI reaches or exceeds 40% after a 2-percentage-point "
            "interest-rate increase."
        )

        if market_data["status"] == "AVAILABLE":
            reasoning += (
                " The latest Central Bank of Ireland mortgage-rate "
                f"benchmark is {market_data['rate_percent']}%, "
                f"dated {market_data['observation_date']}. "
                "This is external market context and is not substituted "
                "for the applicant's mortgage rate."
            )
            data_status = "CALCULATED_WITH_EXTERNAL_MARKET_DATA"
        else:
            reasoning += (
                " External Central Bank market data is unavailable; "
                "stress calculations use the applicant's supplied rate."
            )
            data_status = "CALCULATED_WITHOUT_EXTERNAL_MARKET_DATA"

        if property_market_scenario is not None:
            reasoning += (
                " The 15% property-value downturn scenario produces "
                f"a stressed LTV of "
                f"{property_market_scenario['stressed_ltv_percent']}%."
            )

        return {
            "current_interest_rate_percent": current_rate,
            "stressed_interest_rate_percent": stressed_rate,
            "current_monthly_mortgage_eur": round(
                current_monthly, 2
            ),
            "stressed_monthly_mortgage_eur": stressed_monthly,
            "current_dti_percent": round(current_dti, 2),
            "stressed_dti_percent": stressed_dti,
            "stays_below_40_percent": verdict == "PASS",
            "verdict": verdict,
            "reasoning": reasoning,
            "data_status": data_status,
            "calculation_data_status": "CALCULATED_FROM_USER_INPUTS",
            "external_market_data": market_data,
            "interest_rate_scenarios": interest_rate_scenarios,
            "property_market_scenario": property_market_scenario,
        }
