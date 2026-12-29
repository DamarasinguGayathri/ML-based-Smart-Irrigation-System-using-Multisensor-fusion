
import pandas as pd
import joblib

from pathlib import Path
from sklearn.model_selection import train_test_split
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder
from sklearn.pipeline import Pipeline

from sklearn.tree import DecisionTreeClassifier
from sklearn.ensemble import RandomForestClassifier

from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    classification_report,
    confusion_matrix
)

# 1. PROJECT PATHS
BASE_DIR = Path(__file__).resolve().parent
DATASET_PATH = BASE_DIR / "dataset" / "cleaned_irrigation_dataset.csv"
MODEL_DIR = BASE_DIR / "models"

MODEL_DIR.mkdir(exist_ok=True)

# 2. LOAD DATASET
df = pd.read_csv(DATASET_PATH)

X = df.drop(columns=["irrigation_required"])
y = df["irrigation_required"]

numeric_features = [
    "temperature",
    "humidity",
    "moisture",
    "rainfall"
]

categorical_features = [
    "crop_type",
    "soil_type"
]

# 3. SPLIT DATASET
X_train, X_test, y_train, y_test = train_test_split(
    X,
    y,
    test_size=0.20,
    random_state=42,
    stratify=y
)

print("Training records:", len(X_train))
print("Testing records:", len(X_test))

# 4. MODEL DEFINITIONS
models = {
    "Decision Tree": DecisionTreeClassifier(
        random_state=42
    ),

    "Random Forest": RandomForestClassifier(
        n_estimators=100,
        random_state=42,
        n_jobs=-1
    )
}

results = []
trained_pipelines = {}

# 5. TRAIN AND EVALUATE
for name, classifier in models.items():

    print("\n" + "=" * 50)
    print(name)
    print("=" * 50)

    # Create a fresh preprocessor for each model
    preprocessor = ColumnTransformer(
        transformers=[
            (
                "categorical",
                OneHotEncoder(handle_unknown="ignore"),
                categorical_features
            )
        ],
        remainder="passthrough"
    )

    pipeline = Pipeline([
        ("preprocessor", preprocessor),
        ("classifier", classifier)
    ])

    pipeline.fit(X_train, y_train)

    trained_pipelines[name] = pipeline

    train_predictions = pipeline.predict(X_train)
    test_predictions = pipeline.predict(X_test)

    train_accuracy = accuracy_score(
        y_train, train_predictions
    )

    accuracy = accuracy_score(
        y_test, test_predictions
    )

    precision = precision_score(
        y_test, test_predictions,
        zero_division=0
    )

    recall = recall_score(
        y_test, test_predictions,
        zero_division=0
    )

    f1 = f1_score(
        y_test, test_predictions,
        zero_division=0
    )

    results.append({
        "Model": name,
        "Training Accuracy": train_accuracy,
        "Testing Accuracy": accuracy,
        "Precision": precision,
        "Recall": recall,
        "F1 Score": f1
    })

    print(f"Training Accuracy: {train_accuracy:.4f}")
    print(f"Testing Accuracy:  {accuracy:.4f}")
    print(f"Precision:         {precision:.4f}")
    print(f"Recall:            {recall:.4f}")
    print(f"F1 Score:          {f1:.4f}")

    print("\nClassification Report:")
    print(classification_report(
        y_test,
        test_predictions,
        labels=[0, 1],
        target_names=[
            "No Irrigation",
            "Irrigation Required"
        ],
        zero_division=0
    ))

    print("Confusion Matrix:")
    print(confusion_matrix(y_test, test_predictions))


# 6. MODEL COMPARISON
results_df = pd.DataFrame(results)

print("\nFINAL MODEL COMPARISON")
print(results_df.to_string(index=False))


# 7. RANDOM FOREST FEATURE IMPORTANCE
rf_pipeline = trained_pipelines["Random Forest"]

feature_names = (
    rf_pipeline
    .named_steps["preprocessor"]
    .get_feature_names_out()
)

importance_values = (
    rf_pipeline
    .named_steps["classifier"]
    .feature_importances_
)

importance_df = pd.DataFrame({
    "Feature": feature_names,
    "Importance": importance_values
})

importance_df = importance_df.sort_values(
    by="Importance",
    ascending=False
)

print("\nRANDOM FOREST FEATURE IMPORTANCE")
print(importance_df.to_string(index=False))


# 8. SAVE TRAINED RANDOM FOREST PIPELINE
MODEL_PATH = MODEL_DIR / "random_forest_pipeline.joblib"

joblib.dump(rf_pipeline, MODEL_PATH)

print("\nRandom Forest pipeline saved successfully!")
print("Model location:", MODEL_PATH)
