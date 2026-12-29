
import pandas as pd
import joblib

from pathlib import Path

# 1. LOAD TRAINED MODEL
BASE_DIR = Path(__file__).resolve().parent

MODEL_PATH = BASE_DIR / "models" / "random_forest_pipeline.joblib"

model = joblib.load(MODEL_PATH)

# 2. GET VALID CROP AND SOIL CATEGORIES
encoder = (
    model.named_steps["preprocessor"]
    .named_transformers_["categorical"]
)

crop_options = encoder.categories_[0]
soil_options = encoder.categories_[1]

print("\n========== SMART IRRIGATION SYSTEM ==========")

print("\nAvailable Crops:")
print(", ".join(crop_options))

print("\nAvailable Soil Types:")
print(", ".join(soil_options))

# 3. GET USER INPUT
crop = input("\nEnter Crop Type: ").strip().title()
soil = input("Enter Soil Type: ").strip().title()

if crop not in crop_options:
    raise ValueError("Invalid crop type!")

if soil not in soil_options:
    raise ValueError("Invalid soil type!")

temperature = float(input("Enter Temperature (°C): "))
humidity = float(input("Enter Humidity (%): "))
moisture = float(input("Enter Moisture Index: "))
rainfall = float(input("Enter Rainfall (mm): "))

# 4. PREPARE INPUT DATA
input_data = pd.DataFrame([{
    "temperature": temperature,
    "humidity": humidity,
    "moisture": moisture,
    "soil_type": soil,
    "crop_type": crop,
    "rainfall": rainfall
}])

# 5. PREDICT
prediction = model.predict(input_data)[0]

probabilities = model.predict_proba(input_data)[0]
positive_index = list(model.classes_).index(1)

probability = probabilities[positive_index]

# 6. DISPLAY RESULT
print("\n========== PREDICTION RESULT ==========")

if prediction == 1:
    print("Irrigation Required")
else:
    print("No Irrigation Required")

print(f"Model-estimated probability of irrigation: {probability:.2%}")

print("\n=======================================")
