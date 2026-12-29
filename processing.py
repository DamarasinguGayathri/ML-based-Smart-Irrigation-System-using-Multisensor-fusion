
import pandas as pd

# 1. LOAD THE DATASET
df = pd.read_csv("dataset/crop_irrigation_dataset.csv")

print("Original dataset shape:", df.shape)


# 2. STANDARDIZE COLUMN NAMES
# Convert column names to lowercase snake_case
df.columns = (
    df.columns
    .str.strip()
    .str.lower()
    .str.replace(" ", "_")
)

# Correct inconsistent spellings
df = df.rename(columns={
    "temparature": "temperature",
    "rain_fall": "rainfall"
})

# Standardize categorical values
df["crop_type"] = df["crop_type"].str.strip().str.title()
df["soil_type"] = df["soil_type"].str.strip().str.title()

print("\nStandardized columns:")
print(df.columns.tolist())


# 3. CHECK UNIQUE CATEGORIES
print("\nUnique crop types:")
print(sorted(df["crop_type"].unique()))

print("\nTotal crop types:", df["crop_type"].nunique())

print("\nUnique soil types:")
print(sorted(df["soil_type"].unique()))

print("\nTotal soil types:", df["soil_type"].nunique())


# 4. SEPARATE INPUT FEATURES (X) AND TARGET (y)
X = df.drop(columns=["irrigation_required"])
y = df["irrigation_required"]

print("\nInput features shape:", X.shape)
print("Target shape:", y.shape)

print("\nTarget distribution:")
print(y.value_counts())


# 5. ENCODE CATEGORICAL FEATURES
# Convert crop_type and soil_type into numerical columns
categorical_columns = ["crop_type", "soil_type"]

X_encoded = pd.get_dummies(
    X,
    columns=categorical_columns,
    dtype=int
)

print("\nEncoded feature shape:", X_encoded.shape)
print("\nEncoded feature columns:")
print(X_encoded.columns.tolist())

print("\nFirst five encoded rows:")
print(X_encoded.head())


# OPTIONAL: SAVE CLEANED DATASET
df.to_csv("dataset/cleaned_irrigation_dataset.csv", index=False)

print("\nPreprocessing completed successfully!")
