
"""
Train a baseline Irish property-listing price model.

Input:
    data/AL-AI-Engine/irish_house_properties_2024.zip

Outputs:
    data/AL-AI-Engine/processed/irish_property_listings_cleaned.csv
    code/AL-AI-Engine/models/property_valuation_model.joblib
    code/AL-AI-Engine/models/property_valuation_metadata.json

Run from the AL-AI-Engine directory:
    python scripts/train_valuation_model.py

Dependencies:
    python -m pip install pandas scikit-learn joblib
"""

from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import joblib
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder


REPO_ROOT = Path(__file__).resolve().parents[3]

INPUT_ZIP = (
    REPO_ROOT
    / "data"
    / "AL-AI-Engine"
    / "irish_house_properties_2024.zip"
)

PROCESSED_DIR = (
    REPO_ROOT
    / "data"
    / "AL-AI-Engine"
    / "processed"
)

MODEL_DIR = (
    REPO_ROOT
    / "code"
    / "AL-AI-Engine"
    / "models"
)


ALIASES = {
    "price": [
        "price",
        "asking price",
        "property price",
        "listing price",
    ],
    "bedrooms": [
        "bedrooms",
        "bedroom",
        "beds",
        "no. of bedrooms",
        "number of bedrooms",
    ],
    "bathrooms": [
        "bathrooms",
        "bathroom",
        "baths",
        "no. of bathrooms",
        "number of bathrooms",
    ],
    "floor_area": [
        "floor area",
        "floor area (m2)",
        "floor_area",
        "size",
        "area (sqm)",
    ],
    "ber": [
        "ber",
        "ber rating",
        "energy rating",
    ],
    "county": [
        "county",
    ],
    "area": [
        "area",
        "location",
        "town",
        "locality",
    ],
    "property_type": [
        "property type",
        "type",
        "building type",
    ],
    "latitude": [
        "latitude",
        "lat",
    ],
    "longitude": [
        "longitude",
        "lon",
        "lng",
    ],
}


def normalise_heading(value: object) -> str:
    return re.sub(
        r"[^a-z0-9]+",
        " ",
        str(value).strip().lower(),
    ).strip()


def load_csv_from_zip(archive: Path) -> pd.DataFrame:

    if not archive.exists():
        raise FileNotFoundError(
            f"Dataset archive not found: {archive}"
        )

    with zipfile.ZipFile(archive) as zip_file:

        csv_names = [
            name
            for name in zip_file.namelist()
            if name.lower().endswith(".csv")
        ]

        if not csv_names:
            raise ValueError(
                "The ZIP archive does not contain a CSV file."
            )

        chosen_csv = max(
            csv_names,
            key=lambda name: zip_file.getinfo(name).file_size,
        )

        with zip_file.open(chosen_csv) as stream:
            return pd.read_csv(stream)


def map_columns(df: pd.DataFrame) -> dict[str, str]:

    normalised_columns = {
        normalise_heading(column): column
        for column in df.columns
    }

    mapped = {}

    for canonical, candidates in ALIASES.items():

        for candidate in candidates:

            key = normalise_heading(candidate)

            if key in normalised_columns:
                mapped[canonical] = normalised_columns[key]
                break

    if "price" not in mapped:
        raise ValueError(
            "Could not identify the price column. "
            f"Columns found: {list(df.columns)}"
        )

    return mapped


def main() -> None:

    print("Loading Irish property dataset...")

    raw = load_csv_from_zip(INPUT_ZIP)

    print(f"Source records: {len(raw):,}")

    columns = map_columns(raw)

    print("Detected columns:")

    for canonical, original in columns.items():
        print(f"  {canonical}: {original}")

    df = pd.DataFrame()

    for canonical, original in columns.items():
        df[canonical] = raw[original]

    # Convert price into a numeric EUR value.
    price_text = (
        df["price"]
        .astype(str)
        .str.replace(r"[€,]", "", regex=True)
        .str.replace(r"[^0-9.]", "", regex=True)
    )

    df["price"] = pd.to_numeric(
        price_text,
        errors="coerce",
    )

    # Convert numerical property features.
    numeric_columns = [
        "bedrooms",
        "bathrooms",
        "floor_area",
        "latitude",
        "longitude",
    ]

    for column in numeric_columns:

        if column in df.columns:

            df[column] = pd.to_numeric(
                df[column]
                .astype(str)
                .str.replace(r"[^0-9.-]", "", regex=True),
                errors="coerce",
            )

    # Remove invalid or implausible prices.
    df = df.dropna(subset=["price"])

    df = df[
        df["price"].between(
            20_000,
            5_000_000,
        )
    ]

    # Remove implausible property sizes.
    if "floor_area" in df.columns:

        df = df[
            df["floor_area"].isna()
            | df["floor_area"].between(15, 1_000)
        ]

    # Remove implausible bedroom counts.
    if "bedrooms" in df.columns:

        df = df[
            df["bedrooms"].isna()
            | df["bedrooms"].between(1, 15)
        ]

    # Remove implausible bathroom counts.
    if "bathrooms" in df.columns:

        df = df[
            df["bathrooms"].isna()
            | df["bathrooms"].between(1, 15)
        ]

    # Remove site listings rather than residential properties.
    if "property_type" in df.columns:

        site_mask = df["property_type"].astype(str).str.contains(
            r"\bsite\b",
            case=False,
            na=False,
        )

        df = df[~site_mask]

    feature_candidates = [
        column
        for column in [
            "bedrooms",
            "bathrooms",
            "floor_area",
            "latitude",
            "longitude",
            "ber",
            "county",
            "area",
            "property_type",
        ]
        if column in df.columns
    ]

    if len(df) < 100:
        raise ValueError(
            f"Only {len(df)} usable records remain. "
            "Refusing to train the model."
        )

    if not feature_candidates:
        raise ValueError(
            "No supported property features were detected."
        )

    # Save the cleaned dataset separately.
    PROCESSED_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    MODEL_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    cleaned_path = (
        PROCESSED_DIR
        / "irish_property_listings_cleaned.csv"
    )

    df.to_csv(
        cleaned_path,
        index=False,
    )

    print(f"Cleaned records: {len(df):,}")
    print(f"Features: {', '.join(feature_candidates)}")

    # Separate model inputs and target.
    X = df[feature_candidates].copy()
    y = df["price"]

    numeric_features = [
        column
        for column in feature_candidates
        if column in [
            "bedrooms",
            "bathrooms",
            "floor_area",
            "latitude",
            "longitude",
        ]
    ]

    categorical_features = [
        column
        for column in feature_candidates
        if column not in numeric_features
    ]

    # Prepare numerical features.
    numeric_pipeline = Pipeline(
        steps=[
            (
                "imputer",
                SimpleImputer(strategy="median"),
            ),
        ]
    )

    # Prepare categorical features.
    categorical_pipeline = Pipeline(
        steps=[
            (
                "imputer",
                SimpleImputer(strategy="most_frequent"),
            ),
            (
                "onehot",
                OneHotEncoder(handle_unknown="ignore"),
            ),
        ]
    )

    transformers = []

    if numeric_features:
        transformers.append(
            (
                "numeric",
                numeric_pipeline,
                numeric_features,
            )
        )

    if categorical_features:
        transformers.append(
            (
                "categorical",
                categorical_pipeline,
                categorical_features,
            )
        )

    preprocessor = ColumnTransformer(
        transformers=transformers,
    )

    # Random Forest baseline.
    model = Pipeline(
        steps=[
            (
                "preprocessor",
                preprocessor,
            ),
            (
                "regressor",
                RandomForestRegressor(
                    n_estimators=300,
                    min_samples_leaf=2,
                    random_state=42,
                    n_jobs=-1,
                ),
            ),
        ]
    )

    # Split into training and testing records.
    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y,
        test_size=0.20,
        random_state=42,
    )

    print("Training model...")

    model.fit(
        X_train,
        y_train,
    )

    predictions = model.predict(X_test)

    mae = float(
        mean_absolute_error(
            y_test,
            predictions,
        )
    )

    r2 = float(
        r2_score(
            y_test,
            predictions,
        )
    )

    # Save trained model.
    model_path = (
        MODEL_DIR
        / "property_valuation_model.joblib"
    )

    joblib.dump(
        model,
        model_path,
    )

    # Save model metadata.
    metadata = {
        "model_name": (
            "Irish Property Listings Random Forest Baseline"
        ),
        "model_type": "RandomForestRegressor",
        "dataset": (
            "Ireland House Properties Dataset 2024 (Daft.ie listings)"
        ),
        "target": (
            "Advertised listing price in EUR, "
            "not completed sale price"
        ),
        "feature_columns": feature_candidates,
        "source_rows": int(len(raw)),
        "cleaned_rows": int(len(df)),
        "training_rows": int(len(X_train)),
        "test_rows": int(len(X_test)),
        "mae_eur": mae,
        "r2": r2,
        "trained_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "limitations": [
            (
                "Predictions estimate advertised listing prices, "
                "not confirmed sale prices."
            ),
            (
                "Performance is a baseline and must be reviewed "
                "before production use."
            ),
            (
                "Dataset coverage and representativeness may vary "
                "by location and property type."
            ),
        ],
    }

    metadata_path = (
        MODEL_DIR
        / "property_valuation_metadata.json"
    )

    metadata_path.write_text(
        json.dumps(
            metadata,
            indent=2,
        ),
        encoding="utf-8",
    )

    print("\nTraining completed successfully.")
    print("-----------------------------------")
    print(f"Source records: {len(raw):,}")
    print(f"Cleaned records: {len(df):,}")
    print(f"Training records: {len(X_train):,}")
    print(f"Testing records: {len(X_test):,}")
    print(f"Features: {', '.join(feature_candidates)}")
    print(f"MAE: EUR {mae:,.0f}")
    print(f"R²: {r2:.4f}")

    print("\nGenerated files:")
    print(f"Cleaned CSV: {cleaned_path}")
    print(f"Model: {model_path}")
    print(f"Metadata: {metadata_path}")


if __name__ == "__main__":
    main()
