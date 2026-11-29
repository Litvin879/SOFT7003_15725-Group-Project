import io
from urllib.error import URLError

import pytest

import app.market_macro_agent as market_macro_module
from app.agents import (
    AgentModelConfig,
    AssessmentCoordinator,
    ValuationResult,
)
from app.market_macro_agent import MarketMacroAgent


SAMPLE_CENTRAL_BANK_CSV = """ReportingDate,GesmesCode,Series,Observation,Units,Freq,Ref_Area,BS_Rep_Sector,BS_Item,Maturity_Not_Irate,Data_Type_MIR,Amount_Cat,BS_Count_Sector,Currency_Trans,IR_Bus_Cov
29/07/2026,M:IE:B:A2C:A:R:A:2250:EUR:N,New loans for house purchases,3.46,%,Monthly,Ireland,Banks,Loans,Total,AAR,Rate,Total,Households,Euro,New business
29/08/2026,M:IE:B:A2C:A:R:A:2250:EUR:N,New loans for house purchases,3.45,%,Monthly,Ireland,Banks,Loans,Total,AAR,Rate,Total,Households,Euro,New business
29/09/2026,M:IE:B:A2C:A:R:A:2250:EUR:N,New loans for house purchases,3.44,%,Monthly,Ireland,Banks,Loans,Total,AAR,Rate,Total,Households,Euro,New business
"""


@pytest.fixture(autouse=True)
def mock_central_bank_download(monkeypatch):
    """Prevent normal agent tests from making real internet requests."""

    def fake_urlopen(request, timeout=15):
        return io.BytesIO(SAMPLE_CENTRAL_BANK_CSV.encode("utf-8"))

    monkeypatch.setattr(
        market_macro_module,
        "urlopen",
        fake_urlopen,
    )


class TestCustomValuationAgent:
    """Small test engine proving that a custom factory is executed."""

    __test__ = False

    def __init__(self, config):
        self.model_metadata = {
            "provider": config.provider,
            "model_type": config.model_type,
            "model_name": config.model_name,
            "model_id": config.model_id,
            "execution_mode": config.execution_mode,
            "model_loaded": True,
        }

    def run(self, property_details):
        return ValuationResult(
            estimated_value_eur=250000.0,
            valuation_status="MODEL_ESTIMATE",
            explanation="Test valuation engine output.",
            is_demo_estimate=False,
            confidence_level="NOT_ASSESSED",
            confidence_score=None,
            reliability_indicator="TEST_ENGINE",
            confidence_explanation="Test-only engine; no confidence score.",
            model_metadata=self.model_metadata,
        )


def get_assessment(
    asking_price_eur,
    model_configs=None,
    agent_factories=None,
):
    """Run the standard conditional-approval test application."""

    coordinator = AssessmentCoordinator(
        model_configs=model_configs,
        agent_factories=agent_factories,
    )

    return coordinator.run(
        {
            "county": "Kerry",
            "asking_price_eur": asking_price_eur,
        },
        {
            "annual_gross_income": 65000,
            "annual_debt_repayments": 13200,
            "deposit_eur": 70000,
            "principal_eur": 180000,
            "mortgage_term_years": 30,
            "mortgage_interest_rate_percent": 3.6,
            "first_time_buyer": True,
        },
    )


def get_assessment_with_finances(asking_price_eur, finances):
    """Run an assessment with custom financial inputs for scenario tests."""

    coordinator = AssessmentCoordinator()

    return coordinator.run(
        {
            "county": "Kerry",
            "asking_price_eur": asking_price_eur,
        },
        finances,
    )


def get_model_estimate():
    """Get the trained model's estimate for the standard Kerry test property."""

    result = get_assessment(None)
    return result["valuation"]["estimated_value_eur"]


def test_all_four_agents():
    estimated_value = get_model_estimate()
    result = get_assessment(estimated_value)

    assert result["valuation"]["valuation_status"] == "MODEL_ESTIMATE"
    assert result["valuation"]["estimated_value_eur"] == estimated_value
    assert result["valuation"]["reliability_indicator"] == (
        "EXPERIMENTAL_BASELINE"
    )
    assert result["valuation"]["confidence_level"] == "NOT_ASSESSED"
    assert result["valuation"]["confidence_score"] is None

    valuation_agent = next(
        agent for agent in result["agents"]
        if agent["agentName"] == "Property Valuation Agent"
    )
    assert valuation_agent["runtimeModel"]["model_id"] == (
        "irish-property-listings-rf-2024-v1"
    )

    assert result["underwriting"]["recommendation"] == "CONDITIONALLY_APPROVE"
    assert result["underwriting"]["riskTier"] == "MEDIUM"
    assert result["underwriting"]["is_lending_decision"] is False

    assert result["marketMacro"]["stressed_interest_rate_percent"] == 5.6
    assert result["marketMacro"]["verdict"] in ["PASS", "FAIL"]

    assert len(result["agents"]) == 4
    assert result["agents"][2]["agentName"] == "Market & Macro Agent"
    assert result["agents"][3]["agentName"] == "Underwriting Strategist"
    assert result["agents"][1]["runtimeModel"]["runtime_class"] == (
        "AffordabilityAgent"
    )
    assert result["agents"][2]["runtimeModel"]["runtime_class"] == (
        "MarketMacroAgent"
    )
    assert result["agents"][3]["runtimeModel"]["runtime_class"] == (
        "UnderwritingStrategist"
    )

    expected_ltv = round(
        180000 / estimated_value * 100, 2
    )
    assert result["underwriting"]["ltv_percent"] == expected_ltv
    assert result["underwriting"]["loan_to_income_multiple"] == round(
        180000 / 65000, 2
    )

    comparison = result["underwriting"]["valuation_comparison"]
    assert comparison["comparison_status"] == "EQUAL_TO_VALUATION"
    assert comparison["estimated_value_eur"] == estimated_value
    assert comparison["asking_price_eur"] == estimated_value
    assert comparison["difference_eur"] == 0
    assert comparison["difference_percent"] == 0


def test_asking_price_above_valuation_threshold():
    estimated_value = get_model_estimate()
    asking_price = round(estimated_value * 1.08, 2)

    result = get_assessment(asking_price)

    comparison = result["underwriting"]["valuation_comparison"]

    assert comparison["comparison_status"] == "ABOVE_VALUATION_THRESHOLD"
    assert comparison["estimated_value_eur"] == estimated_value
    assert comparison["asking_price_eur"] == asking_price
    assert comparison["difference_eur"] == round(
        asking_price - estimated_value, 2
    )
    assert comparison["difference_percent"] == 8.0
    assert comparison["threshold_percent"] == 5.0


def test_asking_price_unavailable():
    result = get_assessment(None)

    comparison = result["underwriting"]["valuation_comparison"]

    assert comparison["comparison_status"] == "ASKING_PRICE_UNAVAILABLE"
    assert comparison["estimated_value_eur"] == (
        result["valuation"]["estimated_value_eur"]
    )
    assert comparison["estimated_value_eur"] > 0
    assert comparison["asking_price_eur"] is None
    assert comparison["difference_eur"] is None
    assert comparison["difference_percent"] is None


def test_each_agent_has_independent_model_configuration():
    result = get_assessment(250000)

    configurations = result["model_configuration"]

    assert set(configurations.keys()) == {
        "property_valuation",
        "affordability",
        "market_macro",
        "underwriting",
    }

    assert configurations["property_valuation"]["model_id"] == (
        "irish-property-listings-rf-2024-v1"
    )
    assert configurations["affordability"]["model_id"] == (
        "affordability-python-v1"
    )
    assert configurations["market_macro"]["model_id"] == (
        "market-macro-python-v1"
    )
    assert configurations["underwriting"]["model_id"] == (
        "underwriting-python-v1"
    )


def test_custom_model_configuration_selects_its_registered_engine():
    custom_valuation_config = AgentModelConfig(
        provider="local",
        model_type="machine_learning",
        model_name="Future Property Valuation Model",
        model_id="property-model-test-v1",
        execution_mode="local",
        fallback_enabled=True,
        fallback_provider="built_in",
        fallback_model_name="Property Valuation Demonstration Engine",
        fallback_model_id="property-valuation-demo-v1",
        model_options={"purpose": "factory-selection-test"},
    )

    result = get_assessment(
        250000,
        model_configs={"property_valuation": custom_valuation_config},
        agent_factories={
            (
                "property_valuation",
                "local",
                "machine_learning",
                "local",
            ): lambda config: TestCustomValuationAgent(config)
        },
    )

    valuation_config = result["model_configuration"]["property_valuation"]

    assert valuation_config["provider"] == "local"
    assert valuation_config["model_type"] == "machine_learning"
    assert valuation_config["model_name"] == "Future Property Valuation Model"
    assert valuation_config["model_id"] == "property-model-test-v1"
    assert valuation_config["execution_mode"] == "local"
    assert valuation_config["model_options"]["purpose"] == (
        "factory-selection-test"
    )

    assert result["agents"][0]["model"]["model_id"] == (
        "property-model-test-v1"
    )
    assert result["agents"][0]["runtimeModel"]["model_id"] == (
        "property-model-test-v1"
    )
    assert result["agents"][0]["runtimeModel"]["model_type"] == (
        "machine_learning"
    )
    assert result["model_configuration"]["affordability"]["model_id"] == (
        "affordability-python-v1"
    )


def test_unsupported_model_configuration_requires_a_registered_factory():
    unsupported_config = AgentModelConfig(
        provider="local",
        model_type="unregistered_model",
        model_name="Unregistered Model",
        model_id="unregistered-v1",
        execution_mode="local",
        fallback_enabled=True,
        fallback_provider="built_in",
        fallback_model_name="Fallback",
        fallback_model_id="fallback-v1",
    )

    with pytest.raises(ValueError, match="No execution engine is registered"):
        AssessmentCoordinator(
            model_configs={"property_valuation": unsupported_config}
        )


def test_affordability_output_explains_its_calculation_and_scope():
    result = get_assessment(250000)
    affordability = result["affordability"]

    assert affordability["assessment_status"] == "CALCULATED_NOT_APPROVED"
    assert "annual debt repayments" in affordability["calculation_method"]
    assert "existing debt repayments only" in affordability["reasoning"]
    assert any(
        "excludes the proposed mortgage repayment" in limitation
        for limitation in affordability["limitations"]
    )
    assert result["agents"][1]["reasoning"] == affordability["reasoning"]


def test_valuation_model_path_and_fallback_are_configurable(tmp_path):
    missing_model = tmp_path / "missing-model.joblib"
    missing_metadata = tmp_path / "missing-metadata.json"
    config = AgentModelConfig(
        provider="built_in",
        model_type="scikit_learn_random_forest",
        model_name="Configured Valuation Model",
        model_id="configured-valuation-v2",
        execution_mode="local_inference",
        fallback_enabled=False,
        fallback_provider="built_in",
        fallback_model_name="Disabled Fallback",
        fallback_model_id="disabled-fallback-v1",
        model_options={
            "model_path": str(missing_model),
            "metadata_path": str(missing_metadata),
        },
    )

    coordinator = AssessmentCoordinator(
        model_configs={"property_valuation": config}
    )

    assert coordinator.valuation_agent.model_path == missing_model
    assert coordinator.valuation_agent.metadata_path == missing_metadata

    with pytest.raises(RuntimeError, match="fallback execution is disabled"):
        coordinator.valuation_agent.run({})


def test_unknown_agent_model_configuration_is_rejected():
    invalid_config = AgentModelConfig(
        provider="built_in",
        model_type="python_rules",
        model_name="Test Model",
        model_id="test-model-v1",
        execution_mode="deterministic",
        fallback_enabled=True,
        fallback_provider="built_in",
        fallback_model_name="Test Fallback",
        fallback_model_id="test-fallback-v1",
    )

    with pytest.raises(ValueError, match="Unknown agent model configuration"):
        AssessmentCoordinator(
            model_configs={
                "unknown_agent": invalid_config,
            }
        )


def test_central_bank_latest_observation_is_retrieved():
    result = MarketMacroAgent()._fetch_latest_mortgage_rate()

    assert result["status"] == "AVAILABLE"
    assert result["rate_percent"] == 3.44
    assert result["observation_date"] == "2026-09-29"
    assert result["series_code"] == MarketMacroAgent.SERIES_CODE
    assert result["frequency"] == "Monthly"
    assert result["units"] == "%"


def test_central_bank_data_ignores_invalid_observations(monkeypatch):
    csv_content = """ReportingDate,GesmesCode,Series,Observation
29/08/2026,M:IE:B:A2C:A:R:A:2250:EUR:N,New loans for house purchases,3.45
29/09/2026,M:IE:B:A2C:A:R:A:2250:EUR:N,New loans for house purchases,NA
"""

    def fake_urlopen(request, timeout=15):
        return io.BytesIO(csv_content.encode("utf-8"))

    monkeypatch.setattr(
        market_macro_module,
        "urlopen",
        fake_urlopen,
    )

    result = MarketMacroAgent()._fetch_latest_mortgage_rate()

    assert result["status"] == "AVAILABLE"
    assert result["rate_percent"] == 3.45
    assert result["observation_date"] == "2026-08-29"


def test_central_bank_data_unavailable_when_download_fails(monkeypatch):
    def failed_urlopen(request, timeout=15):
        raise URLError("Connection unavailable")

    monkeypatch.setattr(
        market_macro_module,
        "urlopen",
        failed_urlopen,
    )

    result = MarketMacroAgent()._fetch_latest_mortgage_rate()

    assert result["status"] == "UNAVAILABLE"
    assert "reason" in result
    assert "source" in result


def test_market_macro_keeps_external_rate_separate_from_applicant_rate():
    result = MarketMacroAgent().run(
        {
            "principal_eur": 282000,
            "annual_gross_income": 65000,
            "annual_debt_repayments": 12000,
            "mortgage_term_years": 30,
            "mortgage_interest_rate_percent": 4.1,
        }
    )

    assert result["current_interest_rate_percent"] == 4.1
    assert result["stressed_interest_rate_percent"] == 6.1

    assert result["external_market_data"]["rate_percent"] == 3.44
    assert result["external_market_data"]["status"] == "AVAILABLE"

    assert result["calculation_data_status"] == (
        "CALCULATED_FROM_USER_INPUTS"
    )


def test_three_interest_rate_stress_scenarios_are_returned():
    result = MarketMacroAgent().run(
        {
            "principal_eur": 180000,
            "annual_gross_income": 65000,
            "annual_debt_repayments": 13200,
            "mortgage_term_years": 30,
            "mortgage_interest_rate_percent": 3.6,
        }
    )

    scenarios = result["interest_rate_scenarios"]

    assert len(scenarios) == 3

    assert [
        scenario["shock_basis_points"] for scenario in scenarios
    ] == [100, 200, 300]

    assert [
        scenario["stressed_interest_rate_percent"]
        for scenario in scenarios
    ] == [4.6, 5.6, 6.6]

    for scenario in scenarios:
        assert scenario["stressed_monthly_mortgage_eur"] > 0
        assert scenario["stressed_dti_percent"] > 0
        assert scenario["verdict"] in ["PASS", "FAIL"]


def test_property_downturn_scenario_passes_when_stressed_ltv_is_below_90():
    result = MarketMacroAgent().run(
        {
            "principal_eur": 180000,
            "annual_gross_income": 65000,
            "annual_debt_repayments": 13200,
            "mortgage_term_years": 30,
            "mortgage_interest_rate_percent": 3.6,
        },
        estimated_value_eur=250000,
    )

    scenario = result["property_market_scenario"]

    assert scenario["scenario"] == "PROPERTY_VALUE_DOWN_15_PERCENT"
    assert scenario["base_property_value_eur"] == 250000
    assert scenario["property_value_reduction_percent"] == 15
    assert scenario["stressed_property_value_eur"] == 212500
    assert scenario["stressed_ltv_percent"] < 90
    assert scenario["verdict"] == "PASS"


def test_property_downturn_causes_decline_when_stressed_ltv_exceeds_90():
    result = get_assessment_with_finances(
        250000,
        {
            "annual_gross_income": 65000,
            "annual_debt_repayments": 12000,
            "deposit_eur": 50000,
            "principal_eur": 220000,
            "mortgage_term_years": 30,
            "mortgage_interest_rate_percent": 3.6,
            "first_time_buyer": True,
        },
    )

    scenario = result["marketMacro"]["property_market_scenario"]

    assert scenario["stressed_ltv_percent"] > 90
    assert scenario["verdict"] == "FAIL"

    assert result["underwriting"]["recommendation"] == "DECLINE"

    assert any(
        "15% property-value downturn" in reason
        for reason in result["underwriting"]["reasoning"]
    )


def test_credit_memo_is_exposed_at_top_level():
    result = get_assessment(250000)

    memo = result["finalCreditMemo"]

    assert memo["schemaVersion"] == 1
    assert isinstance(memo["summary"], str)
    assert memo["summary"]
    assert memo["recommendation"] == "REFER"
    assert isinstance(memo["reasons"], list)
    assert isinstance(memo["conditions"], list)

    # The memo is a separate field, not part of the underwriting object.
    assert "finalCreditMemo" not in result["underwriting"]


def test_credit_memo_maps_approve_to_recommend():
    result = get_assessment_with_finances(
        250000,
        {
            "annual_gross_income": 100000,
            "annual_debt_repayments": 0,
            "deposit_eur": 150000,
            "principal_eur": 100000,
            "mortgage_term_years": 30,
            "mortgage_interest_rate_percent": 3.6,
            "first_time_buyer": True,
        },
    )

    assert result["underwriting"]["recommendation"] == "APPROVE"
    assert result["finalCreditMemo"]["recommendation"] == "RECOMMEND"
    assert result["finalCreditMemo"]["reasons"]
    assert result["finalCreditMemo"]["conditions"] == []


def test_credit_memo_maps_conditional_approval_to_refer():
    result = get_assessment(250000)

    assert (
        result["underwriting"]["recommendation"]
        == "CONDITIONALLY_APPROVE"
    )
    assert result["finalCreditMemo"]["recommendation"] == "REFER"
    assert result["finalCreditMemo"]["conditions"]


def test_credit_memo_maps_decline_to_decline():
    result = get_assessment_with_finances(
        250000,
        {
            "annual_gross_income": 65000,
            "annual_debt_repayments": 12000,
            "deposit_eur": 0,
            "principal_eur": 300000,
            "mortgage_term_years": 30,
            "mortgage_interest_rate_percent": 3.6,
            "first_time_buyer": True,
        },
    )

    assert result["underwriting"]["recommendation"] == "DECLINE"
    assert result["finalCreditMemo"]["recommendation"] == "DECLINE"
    assert result["finalCreditMemo"]["reasons"]


def test_credit_memo_does_not_claim_to_be_a_lending_decision():
    result = get_assessment(250000)

    assert result["underwriting"]["is_lending_decision"] is False
    assert "not a final lending decision" in (
        result["finalCreditMemo"]["summary"]
    )