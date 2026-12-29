
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.tree import DecisionTreeClassifier

# Load cleaned dataset
df = pd.read_csv("dataset/cleaned_irrigation_dataset.csv")

# Check how irrigation labels relate to moisture
print("\n1. IRRIGATION LABELS BY MOISTURE")
print(
    df.groupby("irrigation_required")["moisture"]
    .describe()
)

# Check whether moisture alone can predict irrigation
X = df[["moisture"]]
y = df["irrigation_required"]

X_train, X_test, y_train, y_test = train_test_split(
    X, y,
    test_size=0.20,
    random_state=42,
    stratify=y
)

model = DecisionTreeClassifier(random_state=42)
model.fit(X_train, y_train)

print("\n2. MOISTURE-ONLY MODEL")
print("Training Accuracy:", model.score(X_train, y_train))
print("Testing Accuracy:", model.score(X_test, y_test))

print("\n3. MOISTURE DECISION RULE")
print("Tree depth:", model.get_depth())
print("Tree thresholds:")
print(model.tree_.threshold)

# Check if identical input records have conflicting labels
features = [col for col in df.columns
            if col != "irrigation_required"]

conflicts = (
    df.groupby(features)["irrigation_required"]
    .nunique()
)

print("\n4. IDENTICAL INPUTS WITH DIFFERENT LABELS")
print("Conflicting groups:", (conflicts > 1).sum())

print("\nDiagnostics completed!")
