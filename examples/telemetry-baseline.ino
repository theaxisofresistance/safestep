#include <Wire.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <time.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/queue.h>
#include <math.h>
#include <string.h>
#include "safestep_normal_xgb.h"

#define SDA_PIN 23
#define SCL_PIN 22
#define LED_PIN 5
#define TRIG_PIN 19
#define ECHO_PIN 18
#define MPU_ADDR 0x68

// Fill in Wi-Fi credentials before uploading. No MQTT username/password needed.
const char* WIFI_SSID = "Azhar Rudin's iPhone";
const char* WIFI_PASSWORD = "12345678";
const char* MQTT_HOST = "broker.hivemq.com";
const uint16_t MQTT_PORT = 8883;
const char* MQTT_TOPIC = "safestep/telemetry";
// Amazon Root CA 1 verifies the current HiveMQ public broker certificate chain.
// Source: https://www.amazontrust.com/repository/AmazonRootCA1.pem
const char MQTT_ROOT_CA[] PROGMEM = R"PEM(
-----BEGIN CERTIFICATE-----
MIIDQTCCAimgAwIBAgITBmyfz5m/jAo54vB4ikPmljZbyjANBgkqhkiG9w0BAQsF
ADA5MQswCQYDVQQGEwJVUzEPMA0GA1UEChMGQW1hem9uMRkwFwYDVQQDExBBbWF6
b24gUm9vdCBDQSAxMB4XDTE1MDUyNjAwMDAwMFoXDTM4MDExNzAwMDAwMFowOTEL
MAkGA1UEBhMCVVMxDzANBgNVBAoTBkFtYXpvbjEZMBcGA1UEAxMQQW1hem9uIFJv
b3QgQ0EgMTCCASIwDQYJKoZIhvcNAQEBBQADggEPADCCAQoCggEBALJ4gHHKeNXj
ca9HgFB0fW7Y14h29Jlo91ghYPl0hAEvrAIthtOgQ3pOsqTQNroBvo3bSMgHFzZM
9O6II8c+6zf1tRn4SWiw3te5djgdYZ6k/oI2peVKVuRF4fn9tBb6dNqcmzU5L/qw
IFAGbHrQgLKm+a/sRxmPUDgH3KKHOVj4utWp+UhnMJbulHheb4mjUcAwhmahRWa6
VOujw5H5SNz/0egwLX0tdHA114gk957EWW67c4cX8jJGKLhD+rcdqsq08p8kDi1L
93FcXmn/6pUCyziKrlA4b9v7LWIbxcceVOF34GfID5yHI9Y/QCB/IIDEgEw+OyQm
jgSubJrIqg0CAwEAAaNCMEAwDwYDVR0TAQH/BAUwAwEB/zAOBgNVHQ8BAf8EBAMC
AYYwHQYDVR0OBBYEFIQYzIU07LwMlJQuCFmcx7IQTgoIMA0GCSqGSIb3DQEBCwUA
A4IBAQCY8jdaQZChGsV2USggNiMOruYou6r4lK5IpDB/G/wkjUu0yKGX9rbxenDI
U5PMCCjjmCXPI6T53iHTfIUJrU6adTrCC2qJeHZERxhlbI1Bjjt/msv0tadQ1wUs
N+gDS63pYaACbvXy8MWy7Vu33PqUXHeeE6V/Uq2V8viTO96LXFvKWlJbYK8U90vv
o/ufQJVtMVT8QtPHRh8jrdkPSHCa2XV4cdFyQzR1bldZwgJcJmApzyMZFo6IQ6XU
5MsI+yMRQ+hDKXJioaldXgjUkK642M4UwtBV8ob2xJNDd2ZhwLnoQdeXeGADbkpy
rqXRfboQnoZsG4q5WTP468SQvvG5
-----END CERTIFICATE-----
)PEM";
const unsigned long MQTT_PUBLISH_INTERVAL = 250;
unsigned long lastPublish = 0;
struct TelemetryPacket {
  unsigned long capturedAt;
  char payload[256];
};
QueueHandle_t telemetryQueue = nullptr;

float roll = 0, pitch = 0, yaw = 0;
float biasX = 0, biasY = 0, biasZ = 0;
float distance = -1;
bool mpuValid = false, distanceValid = false;
const char* flag = "SENSOR_ERROR";
bool ledState = false;
unsigned long lastTime = 0, lastMPU = 0, lastUltrasonic = 0;
unsigned long lastPrint = 0, lastGoodMPU = 0, lastGoodDistance = 0;
const unsigned long MPU_INTERVAL = 10;
const unsigned long ULTRASONIC_INTERVAL = 100;
const unsigned long PRINT_INTERVAL = 100;
unsigned long inferenceUs = 0;

bool writeReg(byte reg, byte val) {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(reg);
  Wire.write(val);
  return Wire.endTransmission() == 0;
}
void updateLED() {
  unsigned long t = millis() % 1500;

  if (strcmp(flag, "NORMAL") == 0) {
    ledState = false;
  }
  else if (strcmp(flag, "UNEVEN") == 0) {
    ledState = (t < 150) ||
               (t >= 300 && t < 450);
  }
  else if (strcmp(flag, "STEP_DOWN") == 0) {
    ledState = t < 800;
  }
  else if (strcmp(flag, "HOLE") == 0) {
    ledState = t < 800 && (t / 100) % 2 == 0;
  }
  else if (strcmp(flag, "UNCERTAIN") == 0) {
    ledState = (t < 300) ||
               (t >= 600 && t < 900);
  }
  else {
    ledState = (millis() / 100) % 2 == 0;
  }

  digitalWrite(LED_PIN, ledState ? HIGH : LOW);
}
int16_t read16() {
  uint8_t high = Wire.read();
  uint8_t low = Wire.read();
  return (int16_t)((high << 8) | low);
}

bool readSensor(float &ax, float &ay, float &az,
                float &gx, float &gy, float &gz) {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x3B);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((uint8_t)MPU_ADDR, (uint8_t)14) != 14) return false;
  ax = read16() / 16384.0;
  ay = read16() / 16384.0;
  az = read16() / 16384.0;
  read16(); // Temperature
  gx = read16() / 131.0;
  gy = read16() / 131.0;
  gz = read16() / 131.0;
  return true;
}

bool calibrateMPU() {
  Serial.println("Letakkan sensor datar dan diam!");
  delay(3000);
  float ax, ay, az, gx, gy, gz;
  int samples = 0;
  biasX = biasY = biasZ = 0;
  for (int i = 0; i < 500; i++) {
    if (readSensor(ax, ay, az, gx, gy, gz)) {
      biasX += gx;
      biasY += gy;
      biasZ += gz;
      samples++;
    }
    delay(5);
  }
  if (samples < 450) return false;
  biasX /= samples;
  biasY /= samples;
  biasZ /= samples;
  yaw = 0;
  if (!readSensor(ax, ay, az, gx, gy, gz)) return false;
  roll = atan2(ay, az) * RAD_TO_DEG;
  pitch = atan2(-ax, sqrt(ay * ay + az * az)) * RAD_TO_DEG;
  lastTime = micros();
  lastGoodMPU = millis();
  mpuValid = isfinite(roll) && isfinite(pitch);
  return mpuValid;
}

void updateMPU() {
  float ax, ay, az, gx, gy, gz;
  unsigned long now = micros();
  float dt = (now - lastTime) / 1000000.0f;
  lastTime = now;
  if (!readSensor(ax, ay, az, gx, gy, gz)) {
    mpuValid = false;
    return;
  }
  gx -= biasX;
  gy -= biasY;
  gz -= biasZ;
  float accRoll = atan2(ay, az) * RAD_TO_DEG;
  float accPitch = atan2(-ax, sqrt(ay * ay + az * az)) * RAD_TO_DEG;
  // Reset filter after an interruption instead of integrating stale data.
  if (!mpuValid || dt > 0.1f) {
    roll = accRoll;
    pitch = accPitch;
  } else {
    const float alpha = 0.98f;
    yaw += gz * dt; // Logging only, not a model input.
    roll = alpha * (roll + gx * dt) + (1 - alpha) * accRoll;
    pitch = alpha * (pitch + gy * dt) + (1 - alpha) * accPitch;
  }
  mpuValid = isfinite(roll) && isfinite(pitch);
  if (mpuValid) lastGoodMPU = millis();
}

void updateUltrasonic() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long duration = pulseIn(ECHO_PIN, HIGH, 30000UL);
  distance = duration ? duration * 0.0343f / 2.0f : -1;
  distanceValid = distance >= 2 && distance <= 400;
  if (distanceValid) lastGoodDistance = millis();
  else distance = -1;
}

void classifyTerrain() {
  unsigned long now = millis();
  flag = "SENSOR_ERROR";
  inferenceUs = 0;
  if (!mpuValid || !distanceValid || now - lastGoodMPU > 100 ||
      now - lastGoodDistance > 250) return;

  unsigned long start = micros();
  flag = predictTerrain(pitch, roll, distance);
  inferenceUs = micros() - start;
}



void printData() {
  Serial.print("Roll:"); Serial.print(roll, 2);
  Serial.print("\tPitch:"); Serial.print(pitch, 2);
  Serial.print("\tYaw:"); Serial.print(yaw, 2);
  Serial.print("\tDistance:"); Serial.print(distance, 2);
  Serial.print("\tLED:"); Serial.print(ledState ? 1 : 0);
  Serial.print("\tFlag:"); Serial.println(flag);
}

// Only the sensor loop reads sensor globals. Copy a snapshot to a one-slot queue.
void queueTelemetry() {
  if (telemetryQueue == nullptr) return;
  TelemetryPacket packet;
  packet.capturedAt = millis();
  const bool finiteAngles = isfinite(roll) && isfinite(pitch);
  int count = snprintf(packet.payload, sizeof(packet.payload),
      "{\"roll\":%.2f,\"pitch\":%.2f,\"yaw\":%.2f,\"distance\":%.2f,\"led\":%d,\"flag\":\"%s\"}",
      isfinite(roll) ? roll : 0.0f, isfinite(pitch) ? pitch : 0.0f,
      isfinite(yaw) ? yaw : 0.0f, isfinite(distance) ? distance : -1.0f,
      ledState ? 1 : 0, finiteAngles ? flag : "SENSOR_ERROR");
  if (count > 0 && count < (int)sizeof(packet.payload)) {
    xQueueOverwrite(telemetryQueue, &packet); // Drop old snapshots, never block sensors.
  }
}

// All potentially blocking Wi-Fi/TLS/MQTT operations live in this task.
void telemetryTask(void* parameter) {
  WiFiClientSecure secureClient;
  secureClient.setCACert(MQTT_ROOT_CA);
  secureClient.setHandshakeTimeout(15);
  PubSubClient mqtt(secureClient);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setKeepAlive(30);
  mqtt.setSocketTimeout(3);
  if (!mqtt.setBufferSize(512)) {
    Serial.println("MQTT: buffer allocation failed; local monitoring continues");
    vTaskDelete(nullptr);
    return;
  }
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long lastWiFiAttempt = millis();
  unsigned long lastMQTTAttempt = 0;
  bool clockStarted = false;
  bool clockReported = false;
  unsigned long lastNTPAttempt = 0;
  unsigned long sentCount = 0, failedCount = 0, staleCount = 0;
  unsigned long lastStatusPrint = 0;
  bool reportedIP = false;
  char clientId[40];
  snprintf(clientId, sizeof(clientId), "safestep-%012llx",
           (unsigned long long)ESP.getEfuseMac());
  for (;;) {
    unsigned long now = millis();
    if (now - lastStatusPrint >= 5000) {
      lastStatusPrint = now;
      const char* status = WiFi.status() != WL_CONNECTED ? "WAIT_WIFI" :
                           time(nullptr) < 1704067200 ? "WAIT_NTP" :
                           !mqtt.connected() ? "WAIT_MQTT" : "READY";
      Serial.printf("[MQTT STATUS] %s | wifi=%d | mqtt=%d | sent=%lu | failed=%lu | stale=%lu\n",
                    status, (int)WiFi.status(), mqtt.state(), sentCount, failedCount, staleCount);
    }
    if (WiFi.status() != WL_CONNECTED) {
      reportedIP = false;
      clockStarted = false;
      if (mqtt.connected()) mqtt.disconnect();
      if (now - lastWiFiAttempt >= 10000) {
        lastWiFiAttempt = now;
        WiFi.reconnect();
      }
    } else {
      if (!reportedIP) {
        reportedIP = true;
        Serial.printf("[WIFI] CONNECTED ip=%s | broker=%s:%u | topic=%s\n",
                      WiFi.localIP().toString().c_str(), MQTT_HOST, MQTT_PORT, MQTT_TOPIC);
      }
      if (!clockStarted || (time(nullptr) < 1704067200 && now - lastNTPAttempt >= 30000)) {
        // Non-blocking SNTP; retry if DNS/network was unavailable at initial connect.
        lastNTPAttempt = now;
        configTime(0, 0, "time.cloudflare.com", "time.google.com", "pool.ntp.org");
        clockStarted = true;
        Serial.printf("[NTP] Request sent; epoch=%lld | dns=%s | gateway=%s\n",
                      (long long)time(nullptr), WiFi.dnsIP().toString().c_str(),
                      WiFi.gatewayIP().toString().c_str());
      }
      if (time(nullptr) >= 1704067200) {
        if (!clockReported) {
          clockReported = true;
          time_t synced = time(nullptr);
          struct tm utc;
          gmtime_r(&synced, &utc);
          char clockText[32];
          strftime(clockText, sizeof(clockText), "%Y-%m-%d %H:%M:%S UTC", &utc);
          Serial.printf("[NTP] SYNC_OK %s; connecting MQTT\n", clockText);
        }
        if (!mqtt.connected() && now - lastMQTTAttempt >= 5000) {
          lastMQTTAttempt = now;
          if (mqtt.connect(clientId)) Serial.println("MQTT: connected (live monitoring only)");
          else {
            char tlsError[160] = {0};
            int tlsCode = secureClient.lastError(tlsError, sizeof(tlsError));
            Serial.printf("[MQTT CONNECT_FAIL] mqtt=%d | tls=%d | detail=%s | rssi=%d dBm\n",
                          mqtt.state(), tlsCode, tlsError, WiFi.RSSI());
          }
        }
        if (mqtt.connected()) {
          mqtt.loop();
          TelemetryPacket packet;
          if (xQueueReceive(telemetryQueue, &packet, 0) == pdTRUE) {
            if (millis() - packet.capturedAt > 1000) {
              staleCount++;
              Serial.println("[MQTT SKIP] Snapshot lebih dari 1 detik; tidak dikirim");
            } else {
              // QoS 0: true means written to transport, not acknowledged by dashboard.
              bool sent = mqtt.publish(MQTT_TOPIC, packet.payload, false);
              if (sent) sentCount++;
              else failedCount++;
              Serial.printf("[MQTT %s] sent=%lu failed=%lu | topic=%s | payload=%s\n",
                            sent ? "SEND_OK" : "SEND_FAIL", sentCount, failedCount,
                            MQTT_TOPIC, packet.payload);
            }
          }
        }
      }
    }
    vTaskDelay(pdMS_TO_TICKS(10));
  }
}

void startTelemetry() {
  telemetryQueue = xQueueCreate(1, sizeof(TelemetryPacket));
  if (telemetryQueue == nullptr) {
    Serial.println("MQTT: queue allocation failed; local monitoring continues");
    return;
  }
  if (xTaskCreate(telemetryTask, "safestep-mqtt", 8192, nullptr, 0, nullptr) != pdPASS) {
    vQueueDelete(telemetryQueue);
    telemetryQueue = nullptr;
    Serial.println("MQTT: task creation failed; local monitoring continues");
  }
}

void setup() {
  Serial.begin(115200);
  startTelemetry();
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, HIGH);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  digitalWrite(TRIG_PIN, LOW);
  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(100000);
  delay(1000);
  bool configured = writeReg(0x6B, 0x00) && writeReg(0x1B, 0x00) &&
                    writeReg(0x1C, 0x00) && writeReg(0x1A, 0x03);
  delay(500);
  if (!configured || !calibrateMPU()) {
    Serial.println("SENSOR_ERROR: MPU setup/calibration failed");
    while (true) {
      flag = "SENSOR_ERROR";
      distance = -1;
      ledState = true;
      queueTelemetry();
      digitalWrite(LED_PIN, HIGH); delay(150);
      digitalWrite(LED_PIN, LOW); delay(150);
    }
  }
  Serial.println("Kalibrasi selesai!");
}

void loop() {
  unsigned long now = millis();
  if (now - lastMPU >= MPU_INTERVAL) {
    lastMPU = now;
    updateMPU();
  }
  if (now - lastUltrasonic >= ULTRASONIC_INTERVAL) {
    lastUltrasonic = now;
    updateUltrasonic();
    classifyTerrain();
  }
  if (!mpuValid || !distanceValid || millis() - lastGoodMPU > 100 ||
      millis() - lastGoodDistance > 250) {
    flag = "SENSOR_ERROR";
  }
  updateLED();
  if (now - lastPublish >= MQTT_PUBLISH_INTERVAL) {
    lastPublish = now;
    queueTelemetry();
  }
  if (now - lastPrint >= PRINT_INTERVAL) {
    lastPrint = now;
    printData();
  }
}
