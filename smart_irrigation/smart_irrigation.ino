#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <DHT.h>

// -------- WiFi Details --------
const char* ssid = "ESP_TEST";
const char* password = "12345678";

// Flask laptop IP address
const char* serverURL = "http://10.86.13.29:5000";

// -------- Sensor Pins --------
#define DHT_PIN D7
#define DHT_TYPE DHT11

#define SOIL_PIN A0
#define RAIN_PIN D5
#define RELAY_PIN D6

// -------- Relay Logic --------
// Verify your relay module's ON/OFF logic
#define RELAY_ON LOW
#define RELAY_OFF HIGH

// -------- 16x2 I2C LCD Configuration --------
// Common I2C addresses for 16x2 LCD backpacks: 0x27 or 0x3F
#define LCD_ADDRESS 0x27
#define LCD_COLS 16
#define LCD_ROWS 2

LiquidCrystal_I2C lcd(LCD_ADDRESS, LCD_COLS, LCD_ROWS);

// -------- DHT Object --------
DHT dht(DHT_PIN, DHT_TYPE);

// -------- Timing --------
unsigned long lastSensorSend = 0;
unsigned long lastCommandCheck = 0;
unsigned long lastDisplayUpdate = 0;

const unsigned long SENSOR_INTERVAL = 5000;
const unsigned long COMMAND_INTERVAL = 2000;
const unsigned long DISPLAY_INTERVAL = 250;

// Show model decision on LCD before switching to Pump ON / OFF state
const unsigned long LCD_MESSAGE_DURATION = 2000;
// Pump runs for at least 10 seconds, then turns OFF automatically
const unsigned long PUMP_DURATION = 10000;

// -------- Pump & LCD State Machine --------
enum DisplayState {
  STATE_IDLE,
  STATE_SHOW_IRRIGATE_MSG,
  STATE_PUMP_RUNNING,
  STATE_SHOW_NO_IRRIGATE_MSG,
  STATE_PUMP_OFF_MSG
};

DisplayState currentState = STATE_IDLE;
unsigned long stateStartTime = 0;
int lastDecision = -1; // -1 = none yet, 1 = irrigation required, 0 = no irrigation

bool pumpStatus = false;
unsigned long pumpStartTime = 0;

int lastCommandId = -1;

String lastLcdLine0 = "";
String lastLcdLine1 = "";

// -------- Sensor Variables --------
float temperature = 0;
float humidity = 0;

int soilMoisture = 0;
int soilRaw = 0;

bool raining = false;


// ===================================
// PUMP ON
// ===================================

void pumpON() {

  digitalWrite(RELAY_PIN, RELAY_ON);

  pumpStatus = true;

  pumpStartTime = millis();

  Serial.println("PUMP ON");
}


// ===================================
// PUMP OFF
// ===================================

void pumpOFF() {

  digitalWrite(RELAY_PIN, RELAY_OFF);

  pumpStatus = false;

  Serial.println("PUMP OFF");
}


// ===================================
// READ SENSORS
// ===================================

void readSensors() {

  float t = dht.readTemperature();
  float h = dht.readHumidity();

  if (!isnan(t) && !isnan(h)) {

    temperature = t;
    humidity = h;
  }

  soilRaw = analogRead(SOIL_PIN);

  // Initial mapping; calibrate using dry and wet soil
  soilMoisture = map(soilRaw, 1023, 0, 0, 100);

  soilMoisture = constrain(soilMoisture, 0, 100);

  // Common rain sensor modules:
  // LOW = Rain detected
  raining = (digitalRead(RAIN_PIN) == LOW);
}


// ===================================
// SEND SENSOR DATA TO FLASK
// ===================================

void sendSensorData() {

  if (WiFi.status() != WL_CONNECTED) {
    return;
  }

  WiFiClient client;
  HTTPClient http;

  String url = String(serverURL) + "/api/sensors";

  http.begin(client, url);

  http.addHeader(
    "Content-Type",
    "application/json"
  );

  JsonDocument doc;

  doc["temperature"] = temperature;
  doc["humidity"] = humidity;

  doc["soil_moisture"] = soilMoisture;
  doc["soil_moisture_raw"] = soilRaw;

  doc["rain"] = raining;

  doc["pump_status"] = pumpStatus;

  String jsonData;

  serializeJson(doc, jsonData);

  int responseCode = http.POST(jsonData);

  Serial.println("Sensor Data Sent:");
  Serial.println(jsonData);

  Serial.print("Flask Response: ");
  Serial.println(responseCode);

  http.end();
}


// ===================================
// RECEIVE PUMP COMMAND FROM FLASK
// ===================================

void receivePumpCommand() {

  if (WiFi.status() != WL_CONNECTED) {
    return;
  }

  WiFiClient client;
  HTTPClient http;

  String url = String(serverURL) + "/api/command";

  http.begin(client, url);

  int responseCode = http.GET();

  if (responseCode == HTTP_CODE_OK) {

    String response = http.getString();

    JsonDocument doc;

    DeserializationError error =
      deserializeJson(doc, response);

    if (!error) {

      int pump = doc["pump"] | 0;

      int commandId = doc["command_id"] | 0;

      // Execute each new command only once
      if (commandId != lastCommandId) {

        lastCommandId = commandId;

        if (commandId == 0) {
          // Initial server state before any ML recommendation
          pumpOFF();
          lastDecision = -1;
          currentState = STATE_IDLE;
        }
        else if (pump == 1) {
          // Display "Irrigation Required" first, then turn Pump ON for 10 seconds
          pumpOFF();
          lastDecision = 1;
          stateStartTime = millis();
          currentState = STATE_SHOW_IRRIGATE_MSG;
        }
        else {
          // Display "No Irrigation Required" first, then show Pump OFF state
          pumpOFF();
          lastDecision = 0;
          stateStartTime = millis();
          currentState = STATE_SHOW_NO_IRRIGATE_MSG;
        }
      }
    }
  }

  http.end();
}


// ===================================
// AUTOMATIC 10 SECOND TIMER & SEQUENCE
// ===================================

void checkPumpTimer() {

  unsigned long now = millis();

  if (currentState == STATE_SHOW_IRRIGATE_MSG) {
    if (now - stateStartTime >= LCD_MESSAGE_DURATION) {
      pumpON();
      currentState = STATE_PUMP_RUNNING;
    }
  }
  else if (currentState == STATE_PUMP_RUNNING) {
    if (pumpStatus && (now - pumpStartTime >= PUMP_DURATION)) {
      pumpOFF();
      currentState = STATE_PUMP_OFF_MSG;
      Serial.println("10 Seconds Completed");
    }
  }
  else if (currentState == STATE_SHOW_NO_IRRIGATE_MSG) {
    if (now - stateStartTime >= LCD_MESSAGE_DURATION) {
      pumpOFF();
      currentState = STATE_PUMP_OFF_MSG;
    }
  }
}


// ===================================
// 16x2 I2C LCD DISPLAY
// ===================================

String padLcdLine(const String& text) {
  String out = text;
  if (out.length() > LCD_COLS) {
    out = out.substring(0, LCD_COLS);
  }
  while (out.length() < LCD_COLS) {
    out += ' ';
  }
  return out;
}

void writeLCD(const String& line0, const String& line1) {
  String p0 = padLcdLine(line0);
  String p1 = padLcdLine(line1);

  if (p0 == lastLcdLine0 && p1 == lastLcdLine1) {
    return;
  }

  lastLcdLine0 = p0;
  lastLcdLine1 = p1;

  lcd.setCursor(0, 0);
  lcd.print(p0);
  lcd.setCursor(0, 1);
  lcd.print(p1);
}

void updateLCD() {

  switch (currentState) {

    case STATE_SHOW_IRRIGATE_MSG:
      writeLCD("Irrigation", "Required");
      break;

    case STATE_PUMP_RUNNING: {
      unsigned long elapsed = millis() - pumpStartTime;
      unsigned long remaining = (elapsed < PUMP_DURATION)
        ? ((PUMP_DURATION - elapsed + 999) / 1000)
        : 0;
      writeLCD("Pump Turned ON", "Timer: " + String(remaining) + "s");
      break;
    }

    case STATE_SHOW_NO_IRRIGATE_MSG:
      writeLCD("No Irrigation", "Required");
      break;

    case STATE_PUMP_OFF_MSG:
      if (lastDecision == 1) {
        writeLCD("Irrigation Done", "Pump OFF");
      }
      else if (lastDecision == 0) {
        writeLCD("No Irrigation", "Pump OFF");
      }
      else {
        writeLCD("Smart Irrigation", "Pump OFF");
      }
      break;

    case STATE_IDLE:
    default:
      writeLCD("Smart Irrigation", "Pump OFF");
      break;
  }
}


// ===================================
// SETUP
// ===================================

void setup() {

  Serial.begin(115200);

  // Keep relay OFF during startup
  digitalWrite(RELAY_PIN, RELAY_OFF);
  pinMode(RELAY_PIN, OUTPUT);

  pinMode(RAIN_PIN, INPUT);

  dht.begin();

  // 16x2 I2C LCD pins (SDA = D2, SCL = D1)
  Wire.begin(D2, D1);
  lcd.init();
  lcd.backlight();

  writeLCD("Smart Irrigation", "Connecting WiFi");

  // Connect WiFi
  WiFi.mode(WIFI_STA);

WiFi.begin(ssid, password);

Serial.println("Connecting to WiFi...");

int attempts = 0;

while (WiFi.status() != WL_CONNECTED && attempts < 30) {

  delay(500);
  Serial.print(".");
  attempts++;
}

if (WiFi.status() == WL_CONNECTED) {

  Serial.println("\nWiFi Connected!");

  Serial.print("NodeMCU IP: ");
  Serial.println(WiFi.localIP());

}
else {

  Serial.println("\nWiFi Connection Failed!");

  Serial.print("WiFi Status: ");
  Serial.println(WiFi.status());
}

  Serial.println();

  Serial.println("WiFi Connected");

  Serial.print("NodeMCU IP: ");

  Serial.println(WiFi.localIP());

  readSensors();

  currentState = STATE_IDLE;
  updateLCD();
}


// ===================================
// MAIN LOOP
// ===================================

void loop() {

  unsigned long currentMillis = millis();

  // WiFi connection monitoring
  if (WiFi.status() != WL_CONNECTED) {
    if (pumpStatus) {
      pumpOFF();
      currentState = STATE_PUMP_OFF_MSG;
    }
    writeLCD("WiFi Reconnect..", "Pump OFF");
    delay(500);
    return;
  }

  // Send sensor readings every 5 seconds
  if (currentMillis - lastSensorSend >= SENSOR_INTERVAL) {

    lastSensorSend = currentMillis;

    readSensors();

    sendSensorData();
  }

  // Check Flask pump command every 2 seconds
  if (currentMillis - lastCommandCheck >= COMMAND_INTERVAL) {

    lastCommandCheck = currentMillis;

    receivePumpCommand();
  }

  // Advance LCD state machine and stop pump after 10 seconds
  checkPumpTimer();

  // Update 16x2 I2C LCD
  if (currentMillis - lastDisplayUpdate >= DISPLAY_INTERVAL) {

    lastDisplayUpdate = currentMillis;

    updateLCD();
  }
}
