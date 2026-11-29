"""Coordinates the four agents in the academic prototype."""

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable
import json
import re

import joblib
import pandas as pd

from .market_macro_agent import MarketMacroAgent
from .underwriting_strategist import UnderwritingStrategist


@dataclass
class ValuationResult:
    estimated_value_eur: float
    valuation_status: str
    explanation: str
    is_demo_estimate: bool
    confidence_level: str
    confidence_score: float | None
    reliability_indicator: str
    confidence_explanation: str
    model_metadata: dict[str, Any]


@dataclass
class AgentModelConfig:
    """Describes the model or execution engine assigned to an agent."""

    provider: str
    model_type: str
    model_name: str
    model_id: str
    execution_mode: str
    fallback_enabled: bool
    fallback_provider: str
    fallback_model_name: str
    fallback_model_id: str
    model_options: dict[str, Any] = field(default_factory=dict)


DEFAULT_AGENT_MODEL_CONFIGS = {
    "property_valuation": AgentModelConfig(
        provider="built_in",
        model_type="scikit_learn_random_forest",
        model_name="Irish Property Listings Random Forest Baseline",
        model_id="irish-property-listings-rf-2024-v1",
        execution_mode="local_inference",
        fallback_enabled=True,
        fallback_provider="built_in",
        fallback_model_name="Property Valuation Demonstration Engine",
        fallback_model_id="property-valuation-demo-v1",
    ),
    "affordability": AgentModelConfig(
        provider="built_in",
        model_type="python_calculation",
        model_name="Affordability Calculation Engine",
        model_id="affordability-python-v1",
        execution_mode="deterministic",
        fallback_enabled=True,
        fallback_provider="built_in",
        fallback_model_name="Affordability Calculation Engine",
        fallback_model_id="affordability-python-v1",
    ),
    "market_macro": AgentModelConfig(
        provider="built_in",
        model_type="python_rules",
        model_name="Market and Macro Stress Test Engine",
        model_id="market-macro-python-v1",
        execution_mode="deterministic",
        fallback_enabled=True,
        fallback_provider="built_in",
        fallback_model_name="Market and Macro Stress Test Engine",
        fallback_model_id="market-macro-python-v1",
    ),
    "underwriting": AgentModelConfig(
        provider="built_in",
        model_type="python_rules",
        model_name="Underwriting Rules Engine",
        model_id="underwriting-python-v1",
        execution_mode="deterministic",
        fallback_enabled=True,
        fallback_provider="built_in",
        fallback_model_name="Underwriting Rules Engine",
        fallback_model_id="underwriting-python-v1",
    ),
}


class PropertyValuationAgent:
    """Predicts advertised property prices using a trained local model."""

    MODEL_PATH = (
        Path(__file__).resolve().parents[1]
        / "models"
        / "property_valuation_model.joblib"
    )

    METADATA_PATH = (
        Path(__file__).resolve().parents[1]
        / "models"
        / "property_valuation_metadata.json"
    )

    DEMO_VALUE_EUR = 250000.0

    FEATURE_ALIASES = {
        "bedrooms": [
            "bedrooms",
            "number of bedrooms",
            "bedroom",
            "beds",
        ],
        "bathrooms": [
            "bathrooms",
            "number of bathrooms",
            "bathroom",
            "baths",
        ],
        "floor_area": [
            "floor area",
            "floor area m2",
            "floor area sqm",
            "floor_area",
            "size",
        ],
        "latitude": ["latitude", "lat"],
        "longitude": ["longitude", "lon", "lng"],
        "ber": ["ber", "ber rating", "energy rating"],
        "county": ["county"],
        "area": ["area", "location", "town", "locality"],
        "property_type": [
            "property type",
            "type",
            "building type",
        ],
    }

    NUMERIC_FEATURES = {
        "bedrooms",
        "bathrooms",
        "floor_area",
        "latitude",
        "longitude",
    }

    def __init__(
        self,
        model_config: AgentModelConfig | None = None,
    ) -> None:
        self.model_config = model_config or DEFAULT_AGENT_MODEL_CONFIGS[
            "property_valuation"
        ]

        self.model_path = Path(
            self.model_config.model_options.get(
                "model_path",
                self.MODEL_PATH,
            )
        )

        self.metadata_path = Path(
            self.model_config.model_options.get(
                "metadata_path",
                self.METADATA_PATH,
            )
        )

        self.model = None
        self.model_metadata = {}
        self.feature_columns = []

        self._load_model()

    @staticmethod
    def _normalise_name(value: object) -> str:
        return re.sub(
            r"[^a-z0-9]+",
            " ",
            str(value).strip().lower(),
        ).strip()

    def _load_model(self) -> None:
        """Load the trained model and its metadata."""

        try:
            if not self.model_path.exists():
                raise FileNotFoundError(
                    f"Model file not found: {self.model_path}"
                )

            if not self.metadata_path.exists():
                raise FileNotFoundError(
                    f"Model metadata not found: {self.metadata_path}"
                )

            with self.metadata_path.open(
                "r",
                encoding="utf-8",
            ) as file:
                metadata = json.load(file)

            feature_columns = metadata.get("feature_columns")

            if not isinstance(feature_columns, list) or not feature_columns:
                raise ValueError(
                    "Model metadata does not contain valid feature columns."
                )

            self.model = joblib.load(self.model_path)
            self.feature_columns = feature_columns

            self.model_metadata = {
                "provider": self.model_config.provider,
                "model_type": metadata.get(
                    "model_type",
                    self.model_config.model_type,
                ),
                "model_name": self.model_config.model_name,
                "model_id": self.model_config.model_id,
                "execution_mode": self.model_config.execution_mode,
                "fallback_enabled": self.model_config.fallback_enabled,
                "fallback_provider": self.model_config.fallback_provider,
                "fallback_model_name": self.model_config.fallback_model_name,
                "fallback_model_id": self.model_config.fallback_model_id,
                "mae_eur": metadata.get("mae_eur"),
                "r2": metadata.get("r2"),
                "dataset": metadata.get("dataset"),
                "target": metadata.get("target"),
                "feature_columns": feature_columns,
                "training_rows": metadata.get("training_rows"),
                "test_rows": metadata.get("test_rows"),
                "model_loaded": True,
            }

        except Exception as error:
            self.model = None
            self.feature_columns = []

            self.model_metadata = {
                "provider": self.model_config.fallback_provider,
                "model_type": "python_rules",
                "model_name": self.model_config.fallback_model_name,
                "model_id": self.model_config.fallback_model_id,
                "execution_mode": "deterministic_fallback",
                "fallback_enabled": self.model_config.fallback_enabled,
                "fallback_provider": self.model_config.fallback_provider,
                "fallback_model_name": self.model_config.fallback_model_name,
                "fallback_model_id": self.model_config.fallback_model_id,
                "model_loaded": False,
                "model_load_error": str(error),
            }

    def _prepare_features(
        self,
        property_details: dict[str, Any],
    ) -> pd.DataFrame:
        """Convert application property details into model inputs."""

        normalised_input = {
            self._normalise_name(key): value
            for key, value in property_details.items()
        }

        features = {}

        for feature in self.feature_columns:
            aliases = self.FEATURE_ALIASES.get(feature, [feature])
            value = None

            for alias in aliases:
                normalised_alias = self._normalise_name(alias)

                if normalised_alias in normalised_input:
                    value = normalised_input[normalised_alias]
                    break

            if isinstance(value, str):
                value = value.strip()

                if value.lower() in {
                    "",
                    "none",
                    "null",
                    "nan",
                    "n/a",
                    "not available",
                    "not provided",
                }:
                    value = None

            if feature in self.NUMERIC_FEATURES and value is not None:
                try:
                    if isinstance(value, str):
                        value = value.replace(",", "")
                        value = re.sub(r"[^0-9.\-]", "", value)

                    value = float(value)

                    if not pd.notna(value):
                        value = None

                except (TypeError, ValueError):
                    value = None

            features[feature] = value

        return pd.DataFrame(
            [features],
            columns=self.feature_columns,
        )

    def _demo_fallback(self, reason: str) -> ValuationResult:
        """Return the fallback only when the selected config permits it."""

        if not self.model_config.fallback_enabled:
            raise RuntimeError(
                "The configured valuation model is unavailable and "
                "fallback execution is disabled. " + reason
            )

        return ValuationResult(
            estimated_value_eur=self.DEMO_VALUE_EUR,
            valuation_status="DEMO_FALLBACK",
            explanation=(
                "The trained property valuation model could not produce "
                "a prediction. A fixed demonstration value of €250,000 "
                "has been returned instead. This is not a market valuation. "
                f"Fallback reason: {reason}"
            ),
            is_demo_estimate=True,
            confidence_level="NOT_ASSESSED",
            confidence_score=None,
            reliability_indicator="UNVERIFIED_DEMO",
            confidence_explanation=(
                "No confidence score is available. The demonstration "
                "fallback is not based on comparable sales or a validated "
                "valuation process."
            ),
            model_metadata=self.model_metadata,
        )

    def run(
        self,
        property_details: dict[str, Any],
    ) -> ValuationResult:

        if self.model is None:
            return self._demo_fallback(
                "The trained model was not loaded successfully."
            )

        try:
            model_input = self._prepare_features(property_details)

            prediction = float(
                self.model.predict(model_input)[0]
            )

            if not pd.notna(prediction) or prediction <= 0:
                raise ValueError(
                    "The model returned an invalid property price."
                )

            mae = self.model_metadata.get("mae_eur")
            r2 = self.model_metadata.get("r2")

            explanation = (
                "The estimated property price was generated using a "
                "locally trained Random Forest regression model. "
                "The model was trained using Irish advertised property "
                "listing data and property characteristics. Its target "
                "is advertised listing price, not confirmed sale price. "
                "The estimate is experimental and should not be treated "
                "as a professional valuation."
            )

            if mae is not None:
                explanation += (
                    f" The model's recorded test-set mean absolute error "
                    f"was approximately €{float(mae):,.0f}."
                )

            if r2 is not None:
                explanation += (
                    f" Its recorded test-set R² was {float(r2):.4f}."
                )

            return ValuationResult(
                estimated_value_eur=round(prediction, 2),
                valuation_status="MODEL_ESTIMATE",
                explanation=explanation,
                is_demo_estimate=False,
                confidence_level="NOT_ASSESSED",
                confidence_score=None,
                reliability_indicator="EXPERIMENTAL_BASELINE",
                confidence_explanation=(
                    "A numerical confidence score has not been "
                    "established. The recorded test-set MAE describes "
                    "average prediction error across the test dataset; "
                    "it is not a confidence interval for this individual "
                    "property."
                ),
                model_metadata=self.model_metadata,
            )

        except Exception as error:
            return self._demo_fallback(
                f"Model prediction failed: {error}"
            )


class AffordabilityAgent:
    """Calculates basic affordability indicators."""

    def run(self, finances: dict[str, Any]) -> dict[str, Any]:
        annual_income = float(finances["annual_gross_income"])
        annual_debt = float(finances["annual_debt_repayments"])

        if annual_income <= 0:
            raise ValueError(
                "Annual income must be greater than zero."
            )

        dti = (annual_debt / annual_income) * 100.0

        return {
            "annual_gross_income_eur": round(annual_income, 2),
            "annual_debt_repayments_eur": round(annual_debt, 2),
            "monthly_gross_income_eur": round(
                annual_income / 12.0, 2
            ),
            "monthly_debt_repayments_eur": round(
                annual_debt / 12.0, 2
            ),
            "debt_to_income_percent": round(dti, 2),
            "deposit_eur": round(float(finances["deposit_eur"]), 2),
            "mortgage_term_years": int(finances["mortgage_term_years"]),
            "assessment_status": "CALCULATED_NOT_APPROVED",
            "calculation_method": (
                "Existing-debt DTI = annual debt repayments / "
                "annual gross income * 100."
            ),
            "reasoning": (
                f"Annual existing debt repayments of €{annual_debt:,.2f} "
                f"represent {dti:.2f}% of annual gross income of "
                f"€{annual_income:,.2f}. This calculation uses existing "
                "debt repayments only."
            ),
            "limitations": [
                "This existing-debt DTI calculation excludes the proposed "
                "mortgage repayment.",
                "The underwriting strategist separately calculates DTI "
                "including the proposed mortgage repayment.",
                "The result is an indicative calculation, not an approval "
                "or lending decision.",
            ],
            "notice": (
                "This is an indicative calculation only. It is not a "
                "mortgage offer, credit decision, or lending approval."
            ),
        }


class AssessmentCoordinator:
    """Runs all four agents and combines their outputs."""

    def __init__(
        self,
        model_configs: dict[str, AgentModelConfig] | None = None,
        agent_factories: (
            dict[tuple[str, str, str, str], Callable[[AgentModelConfig], Any]]
            | None
        ) = None,
    ) -> None:
        self.model_configs = {
            name: AgentModelConfig(**asdict(config))
            for name, config in DEFAULT_AGENT_MODEL_CONFIGS.items()
        }

        if model_configs:
            unknown_agents = (
                set(model_configs) - set(self.model_configs)
            )

            if unknown_agents:
                raise ValueError(
                    "Unknown agent model configuration(s): "
                    + ", ".join(sorted(unknown_agents))
                )

            for name, config in model_configs.items():
                if not isinstance(config, AgentModelConfig):
                    raise TypeError(
                        f"Configuration for '{name}' must be an "
                        "AgentModelConfig instance."
                    )

                self.model_configs[name] = AgentModelConfig(
                    **asdict(config)
                )

        # A model configuration now selects an actual registered factory.
        # Factories are keyed by agent, provider, model type and execution
        # mode so each agent can use an independent implementation without
        # changing the coordinator or the other agents.
        self.agent_factories = {
            (
                "property_valuation",
                "built_in",
                "scikit_learn_random_forest",
                "local_inference",
            ): lambda config: PropertyValuationAgent(config),
            (
                "affordability",
                "built_in",
                "python_calculation",
                "deterministic",
            ): lambda config: AffordabilityAgent(),
            (
                "market_macro",
                "built_in",
                "python_rules",
                "deterministic",
            ): lambda config: MarketMacroAgent(),
            (
                "underwriting",
                "built_in",
                "python_rules",
                "deterministic",
            ): lambda config: UnderwritingStrategist(),
        }

        if agent_factories:
            for factory_key, factory in agent_factories.items():
                if (
                    not isinstance(factory_key, tuple)
                    or len(factory_key) != 4
                    or factory_key[0] not in self.model_configs
                ):
                    raise ValueError(
                        "Agent factory keys must be "
                        "(agent_name, provider, model_type, execution_mode) "
                        "tuples for a known agent."
                    )

                if not callable(factory):
                    raise TypeError(
                        f"Agent factory for {factory_key!r} must be callable."
                    )

                self.agent_factories[factory_key] = factory

        self.valuation_agent = self._build_agent("property_valuation")
        self.affordability_agent = self._build_agent("affordability")
        self.market_macro_agent = self._build_agent("market_macro")
        self.underwriting_agent = self._build_agent("underwriting")

    def _build_agent(self, agent_name: str) -> Any:
        """Create the configured execution engine for one agent."""

        config = self.model_configs[agent_name]
        factory_key = (
            agent_name,
            config.provider,
            config.model_type,
            config.execution_mode,
        )
        factory = self.agent_factories.get(factory_key)

        if factory is None:
            raise ValueError(
                f"No execution engine is registered for agent "
                f"'{agent_name}' with provider '{config.provider}', "
                f"model type '{config.model_type}' and execution mode "
                f"'{config.execution_mode}'. Register a factory "
                "for this configuration or select a supported model."
            )

        agent = factory(config)

        if agent is None or not callable(getattr(agent, "run", None)):
            raise TypeError(
                f"The execution engine for '{agent_name}' must provide "
                "a callable run() method."
            )

        return agent

    def _model_metadata(self, agent_name: str) -> dict[str, Any]:
        """Return the configured model identity for an agent."""

        return asdict(self.model_configs[agent_name])

    def _runtime_metadata(
        self,
        agent_name: str,
        runtime_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Describe the engine that was actually initialised."""

        if runtime_metadata is not None:
            return dict(runtime_metadata)

        agent = {
            "property_valuation": self.valuation_agent,
            "affordability": self.affordability_agent,
            "market_macro": self.market_macro_agent,
            "underwriting": self.underwriting_agent,
        }[agent_name]

        return {
            **self._model_metadata(agent_name),
            "runtime_class": type(agent).__name__,
            "runtime_module": type(agent).__module__,
            "initialised": True,
        }

    def run(
        self,
        property_details: dict[str, Any],
        finances: dict[str, Any],
    ) -> dict[str, Any]:

        valuation = self.valuation_agent.run(property_details)
        finances = dict(finances)
        demo_assumptions = {}

        if finances.get("principal_eur") is None:
            deposit = float(finances["deposit_eur"])
            calculated_principal = (
                valuation.estimated_value_eur - deposit
            )

            if calculated_principal <= 0:
                raise ValueError(
                    "The deposit must be lower than the estimated "
                    "property value to calculate a mortgage principal."
                )

            finances["principal_eur"] = calculated_principal

            demo_assumptions["principal_eur"] = {
                "value": round(calculated_principal, 2),
                "source": (
                    "Calculated from property valuation minus deposit"
                ),
                "is_demo_assumption": valuation.is_demo_estimate,
            }

        else:
            demo_assumptions["principal_eur"] = {
                "value": round(float(finances["principal_eur"]), 2),
                "source": "Firestore application data",
                "is_demo_assumption": False,
            }

        if (
            finances.get(
                "_mortgage_interest_rate_is_demo_assumption",
                False,
            )
            or finances.get("mortgage_interest_rate_percent") is None
        ):
            if finances.get("mortgage_interest_rate_percent") is None:
                finances["mortgage_interest_rate_percent"] = 4.1

            demo_assumptions["interest_rate_percent"] = {
                "value": float(
                    finances["mortgage_interest_rate_percent"]
                ),
                "source": "Default demonstration interest rate",
                "is_demo_assumption": True,
            }

        else:
            demo_assumptions["interest_rate_percent"] = {
                "value": float(
                    finances["mortgage_interest_rate_percent"]
                ),
                "source": "Firestore application data",
                "is_demo_assumption": False,
            }

        affordability = self.affordability_agent.run(finances)

        market_macro = self.market_macro_agent.run(
            finances,
            estimated_value_eur=valuation.estimated_value_eur,
        )

        underwriting = self.underwriting_agent.run(
            property_details=property_details,
            finances=finances,
            estimated_value_eur=valuation.estimated_value_eur,
            affordability_result=affordability,
            market_macro_result=market_macro,
        )

        final_credit_memo = underwriting.pop("finalCreditMemo")

        # Keep configured identity separate from actual runtime identity.
        valuation_config = self._model_metadata("property_valuation")
        valuation_runtime_model = valuation.model_metadata

        agents = [
            {
                "agentName": "Property Valuation Agent",
                "verdict": valuation.valuation_status,
                "reasoning": valuation.explanation,
                "model": valuation_config,
                "runtimeModel": valuation_runtime_model,
            },
            {
                "agentName": "Affordability Agent",
                "verdict": affordability["assessment_status"],
                "reasoning": affordability["reasoning"],
                "model": self._model_metadata("affordability"),
                "runtimeModel": self._runtime_metadata("affordability"),
            },
            {
                "agentName": "Market & Macro Agent",
                "verdict": market_macro["verdict"],
                "reasoning": market_macro["reasoning"],
                "model": self._model_metadata("market_macro"),
                "runtimeModel": self._runtime_metadata("market_macro"),
            },
            {
                "agentName": "Underwriting Strategist",
                "verdict": underwriting["recommendation"],
                "reasoning": underwriting["reasoning"],
                "model": self._model_metadata("underwriting"),
                "runtimeModel": self._runtime_metadata("underwriting"),
            },
        ]

        return {
            "valuation": {
                "estimated_value_eur": valuation.estimated_value_eur,
                "valuation_status": valuation.valuation_status,
                "explanation": valuation.explanation,
                "is_demo_estimate": valuation.is_demo_estimate,
                "confidence_level": valuation.confidence_level,
                "confidence_score": valuation.confidence_score,
                "reliability_indicator": (
                    valuation.reliability_indicator
                ),
                "confidence_explanation": (
                    valuation.confidence_explanation
                ),
                "model": valuation_runtime_model,
            },
            "affordability": affordability,
            "marketMacro": market_macro,
            "underwriting": underwriting,
            "finalCreditMemo": final_credit_memo,
            "recommendation": underwriting["recommendation"],
            "riskTier": underwriting["riskTier"],
            "demo_assumptions": demo_assumptions,
            "model_configuration": {
                name: self._model_metadata(name)
                for name in self.model_configs
            },
            "agents": agents,
        }