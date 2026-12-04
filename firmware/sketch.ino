/**
 * IoT Smart Locker Firmware - 1 ESP32 dieu khien 2 ngan tu doc lap.
 *   Ngan 1 (LOCKER_ID 1): Relay GPIO 26, Reed GPIO 32
 *   Ngan 2 (LOCKER_ID 2): Relay GPIO 27, Reed GPIO 33
 * LCD 16x2 I2C (GPIO 21, 22): dong 0 = L1, dong 1 = L2. Buzzer GPIO 15.
 * Lenh MQTT duoc xac thuc HMAC-SHA256 + NTP timestamp freshness (<= 60s),
 * khu trung lap QoS 1 (ring buffer 32), ky HMAC cho ban tin status va LWT 2 ngan.
 */
#include <Arduino.h>
#include <ArduinoJson.h>
#include <LiquidCrystal_I2C.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <Wire.h>
#include <time.h>
#include "mbedtls/md.h"

// Cau hinh WiFi & MQTT Broker (dat MQTT_USE_TLS=1 de dung TLS port 8883)
#define MQTT_USE_TLS 0
const char* WIFI_SSID = "Wokwi-GUEST";
const char* WIFI_PASSWORD = "";
const char* MQTT_HOST = "broker.hivemq.com";
const int MQTT_PORT = MQTT_USE_TLS ? 8883 : 1883;
const char* MQTT_USERNAME = "";
const char* MQTT_PASSWORD = "";
const char* MQTT_TOPIC_PREFIX = "iot_smartlocker_2026";
const char* MQTT_SHARED_SECRET = "iot-smartlocker-hmac-secret-2026";

// Phan cung GPIO chung
const int PIN_BUZZER = 15;

// Hang so thoi gian (ms) - non-blocking millis()
const unsigned long UNLOCK_DURATION_MS = 5000UL;
const unsigned long DOOR_TIMEOUT_MS = 30000UL;
const unsigned long HEARTBEAT_INTERVAL_MS = 10000UL;
const unsigned long RECONNECT_INTERVAL_MS = 5000UL;
const unsigned long BEEP_DURATION_MS = 250UL;
const unsigned long ALARM_TOGGLE_MS = 500UL;

const int CHANNEL_COUNT = 2;
const int RECENT_ID_COUNT = 32;
const int COMMAND_ID_LEN = 24;
const long long COMMAND_MAX_AGE_SECONDS = 60LL;
const time_t NTP_VALID_EPOCH = 1700000000LL;

struct LockerChannel {
  int lockerId;
  int pinRelay;
  int pinDoor;
  bool isUnlocked;
  unsigned long unlockedAt;
  bool isDoorOpen;
  unsigned long doorOpenedAt;
  bool doorTimeoutAlert;
  String commandTopic;
  String statusTopic;
};

LockerChannel channels[CHANNEL_COUNT] = {
    {1, 26, 32, false, 0, false, 0, false, "", ""},
    {2, 27, 33, false, 0, false, 0, false, "", ""},
};

char recentCommandIds[RECENT_ID_COUNT][COMMAND_ID_LEN];
int recentCommandHead = 0;

#if MQTT_USE_TLS
WiFiClientSecure wifiClient;
#else
WiFiClient wifiClient;
#endif
PubSubClient mqttClient(wifiClient);
LiquidCrystal_I2C lcd(0x27, 16, 2);

String clientId;
bool shortBeepActive = false;
unsigned long shortBeepUntil = 0;
unsigned long lastAlarmToggle = 0;
bool alarmToneState = false;
unsigned long lastHeartbeatAt = 0;
unsigned long lastReconnectAttempt = 0;
String lastLcdLine[2] = {"", ""};

int findChannel(int lockerId) {
  for (int i = 0; i < CHANNEL_COUNT; i++) {
    if (channels[i].lockerId == lockerId) {
      return i;
    }
  }
  return -1;
}

bool anyAlert() {
  for (int i = 0; i < CHANNEL_COUNT; i++) {
    if (channels[i].doorTimeoutAlert) {
      return true;
    }
  }
  return false;
}

void refreshDisplay() {
  for (int i = 0; i < CHANNEL_COUNT; i++) {
    const LockerChannel& ch = channels[i];
    String state;
    if (ch.doorTimeoutAlert) {
      state = "ALRT";
    } else if (ch.isUnlocked) {
      state = "OPEN";
    } else {
      state = "LOCK";
    }
    String line = "L" + String(ch.lockerId) + " " + state + " DOOR:" + (ch.isDoorOpen ? "OPN" : "CLS");
    if (line != lastLcdLine[i]) {
      lastLcdLine[i] = line;
      lcd.setCursor(0, i);
      lcd.print("                ");
      lcd.setCursor(0, i);
      lcd.print(line.substring(0, 16));
    }
  }
}

// Tinh HMAC-SHA256 (hex thuong) cua message bang MQTT_SHARED_SECRET
void computeHmacHex(const String& message, char* outHex) {
  unsigned char digest[32];
  const mbedtls_md_info_t* info = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);
  mbedtls_md_setup(&ctx, info, 1);
  mbedtls_md_hmac_starts(&ctx, (const unsigned char*)MQTT_SHARED_SECRET, strlen(MQTT_SHARED_SECRET));
  mbedtls_md_hmac_update(&ctx, (const unsigned char*)message.c_str(), message.length());
  mbedtls_md_hmac_finish(&ctx, digest);
  mbedtls_md_free(&ctx);
  for (int i = 0; i < 32; i++) {
    sprintf(outHex + i * 2, "%02x", digest[i]);
  }
  outHex[64] = '\0';
}

// So sanh thoi gian hang so de tranh timing attack
bool secureEquals(const char* a, const char* b, size_t len) {
  unsigned char diff = 0;
  for (size_t i = 0; i < len; i++) {
    diff |= (unsigned char)(a[i] ^ b[i]);
  }
  return diff == 0;
}

bool isDuplicateCommand(const char* commandId) {
  for (int i = 0; i < RECENT_ID_COUNT; i++) {
    if (recentCommandIds[i][0] != '\0' && strcmp(recentCommandIds[i], commandId) == 0) {
      return true;
    }
  }
  return false;
}

void rememberCommand(const char* commandId) {
  strncpy(recentCommandIds[recentCommandHead], commandId, COMMAND_ID_LEN - 1);
  recentCommandIds[recentCommandHead][COMMAND_ID_LEN - 1] = '\0';
  recentCommandHead = (recentCommandHead + 1) % RECENT_ID_COUNT;
}

void publishStatus(int idx, const char* ackCommandId = nullptr) {
  if (!mqttClient.connected()) {
    return;
  }
  const LockerChannel& ch = channels[idx];
  const char* doorStr = ch.isDoorOpen ? "OPEN" : "CLOSED";
  const char* lockStr = ch.isUnlocked ? "UNLOCKED" : "LOCKED";
  const char* alertStr = ch.doorTimeoutAlert ? "DOOR_OPEN_TIMEOUT" : "NONE";
  const char* ackStr = (ackCommandId != nullptr) ? ackCommandId : "";
  unsigned long uptimeMs = millis();
  time_t nowTime = time(nullptr);
  long long nowTs = (nowTime > 0) ? (long long)nowTime : 0LL;

  char tsBuf[24];
  snprintf(tsBuf, sizeof(tsBuf), "%lld", nowTs);
  String statusMsg = String(ch.lockerId) + ":" + doorStr + ":" + lockStr + ":" + alertStr + ":" +
                     ackStr + ":" + String(tsBuf) + ":" + String(uptimeMs);
  char statusHmac[65];
  computeHmacHex(statusMsg, statusHmac);

  JsonDocument doc;
  doc["locker_id"] = ch.lockerId;
  doc["online"] = true;
  doc["door"] = doorStr;
  doc["door_state"] = doorStr;
  doc["lock_state"] = lockStr;
  doc["alert"] = alertStr;
  doc["timestamp"] = nowTs;
  doc["uptime_ms"] = uptimeMs;
  if (ackCommandId != nullptr) {
    doc["ack_command_id"] = ackCommandId;
    doc["ack_status"] = "OK";
  }
  doc["hmac"] = statusHmac;

  char buffer[448];
  size_t len = serializeJson(doc, buffer, sizeof(buffer));
  mqttClient.publish(ch.statusTopic.c_str(), (const uint8_t*)buffer, len, false);
}

void publishAllStatus() {
  for (int i = 0; i < CHANNEL_COUNT; i++) {
    publishStatus(i);
  }
}

void triggerUnlock(int idx, const char* reason, const char* ackCommandId) {
  LockerChannel& ch = channels[idx];
  digitalWrite(ch.pinRelay, HIGH);
  ch.isUnlocked = true;
  ch.unlockedAt = millis();

  digitalWrite(PIN_BUZZER, HIGH);
  shortBeepActive = true;
  shortBeepUntil = millis() + BEEP_DURATION_MS;

  Serial.printf("[LOCKER %d] UNLOCKED (reason=%s)\n", ch.lockerId, reason);
  refreshDisplay();
  publishStatus(idx, ackCommandId);
}

void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, payload, length);
  if (err) {
    Serial.printf("[MQTT] JSON error: %s\n", err.c_str());
    return;
  }

  int targetId = doc["locker_id"] | 0;
  int idx = findChannel(targetId);
  if (idx < 0) {
    return;
  }

  const char* cmd = doc["command"] | (doc["action"] | "");
  const char* commandId = doc["command_id"] | "";
  const char* reason = doc["reason"] | (doc["user_type"] | "REMOTE");
  const char* sig = doc["hmac"] | "";
  long long ts = doc["timestamp"] | 0LL;

  if (commandId[0] == '\0' || strlen(sig) != 64) {
    Serial.println("[MQTT] Rejected: missing command_id or hmac");
    return;
  }

  char tsBuf[24];
  snprintf(tsBuf, sizeof(tsBuf), "%lld", ts);
  String message = String(targetId) + ":" + cmd + ":" + commandId + ":" + String(tsBuf);
  char expected[65];
  computeHmacHex(message, expected);
  if (!secureEquals(expected, sig, 64)) {
    Serial.printf("[MQTT] Rejected: bad HMAC for locker %d\n", targetId);
    return;
  }

  time_t nowEpoch = time(nullptr);
  if (nowEpoch > NTP_VALID_EPOCH) {
    long long diff = (long long)nowEpoch - ts;
    if (diff < 0) {
      diff = -diff;
    }
    if (diff > COMMAND_MAX_AGE_SECONDS) {
      Serial.printf("[MQTT] Rejected: stale/future timestamp for locker %d (diff=%llds)\n", targetId, diff);
      return;
    }
  }

  if (isDuplicateCommand(commandId)) {
    // QoS 1 co the giao lap: khong mo khoa lai, chi gui lai ACK
    Serial.printf("[MQTT] Duplicate command %s ignored\n", commandId);
    publishStatus(idx, commandId);
    return;
  }
  rememberCommand(commandId);

  if (strcmp(cmd, "OPEN") == 0) {
    triggerUnlock(idx, reason, commandId);
  }
}

void ensureConnections() {
  if (WiFi.status() != WL_CONNECTED) {
    return;
  }
  if (mqttClient.connected()) {
    return;
  }

  unsigned long now = millis();
  if (now - lastReconnectAttempt < RECONNECT_INTERVAL_MS && lastReconnectAttempt != 0) {
    return;
  }
  lastReconnectAttempt = now;

  // LWT tren topic chung bao offline dong thoi ca 2 ngan tu kem chu ky HMAC
  unsigned long lwtUptime = millis();
  time_t lwtTime = time(nullptr);
  long long lwtTs = (lwtTime > 0) ? (long long)lwtTime : 0LL;
  char lwtTsBuf[24];
  snprintf(lwtTsBuf, sizeof(lwtTsBuf), "%lld", lwtTs);
  String idList = "";
  for (int i = 0; i < CHANNEL_COUNT; i++) {
    if (i > 0) idList += ",";
    idList += String(channels[i].lockerId);
  }
  String lwtMsg = "LWT:" + idList + ":false:" + String(lwtTsBuf) + ":" + String(lwtUptime);
  char lwtHmac[65];
  computeHmacHex(lwtMsg, lwtHmac);

  JsonDocument lwtDoc;
  JsonArray idsArr = lwtDoc["locker_ids"].to<JsonArray>();
  for (int i = 0; i < CHANNEL_COUNT; i++) {
    idsArr.add(channels[i].lockerId);
  }
  lwtDoc["online"] = false;
  lwtDoc["timestamp"] = lwtTs;
  lwtDoc["uptime_ms"] = lwtUptime;
  lwtDoc["hmac"] = lwtHmac;
  char lwtBuffer[256];
  serializeJson(lwtDoc, lwtBuffer, sizeof(lwtBuffer));

  String lwtTopic = String(MQTT_TOPIC_PREFIX) + "/status";
  Serial.printf("[MQTT] Connecting to %s:%d...\n", MQTT_HOST, MQTT_PORT);
  bool connected = false;
  if (MQTT_USERNAME[0] != '\0') {
    connected = mqttClient.connect(
        clientId.c_str(), MQTT_USERNAME, MQTT_PASSWORD, lwtTopic.c_str(), 1, false, lwtBuffer);
  } else {
    connected = mqttClient.connect(clientId.c_str(), lwtTopic.c_str(), 1, false, lwtBuffer);
  }
  if (connected) {
    Serial.println("[MQTT] Connected.");
    for (int i = 0; i < CHANNEL_COUNT; i++) {
      mqttClient.subscribe(channels[i].commandTopic.c_str(), 1);
    }
    publishAllStatus();
  } else {
    Serial.printf("[MQTT] Connect failed, rc=%d\n", mqttClient.state());
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);

  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_BUZZER, LOW);
  memset(recentCommandIds, 0, sizeof(recentCommandIds));

  for (int i = 0; i < CHANNEL_COUNT; i++) {
    LockerChannel& ch = channels[i];
    pinMode(ch.pinRelay, OUTPUT);
    digitalWrite(ch.pinRelay, LOW);
    pinMode(ch.pinDoor, INPUT_PULLUP);
    ch.isDoorOpen = (digitalRead(ch.pinDoor) == HIGH);
    ch.commandTopic = String(MQTT_TOPIC_PREFIX) + "/locker/" + String(ch.lockerId) + "/command";
    ch.statusTopic = String(MQTT_TOPIC_PREFIX) + "/locker/" + String(ch.lockerId) + "/status";
  }

  Wire.begin(21, 22);
  lcd.init();
  lcd.backlight();
  lcd.clear();
  refreshDisplay();

  clientId = "esp32-locker-" + String((uint32_t)ESP.getEfuseMac(), HEX);
#if MQTT_USE_TLS
  wifiClient.setInsecure();
#endif
  mqttClient.setServer(MQTT_HOST, MQTT_PORT);
  mqttClient.setCallback(onMqttMessage);
  mqttClient.setBufferSize(640);

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  Serial.println("[BOOT] Smart Locker 2-channel firmware started");
}

void loop() {
  ensureConnections();
  if (mqttClient.connected()) {
    mqttClient.loop();
  }

  unsigned long now = millis();

  for (int i = 0; i < CHANNEL_COUNT; i++) {
    LockerChannel& ch = channels[i];

    if (ch.isUnlocked && (now - ch.unlockedAt >= UNLOCK_DURATION_MS)) {
      digitalWrite(ch.pinRelay, LOW);
      ch.isUnlocked = false;
      Serial.printf("[LOCKER %d] AUTO LOCKED (5s elapsed)\n", ch.lockerId);
      refreshDisplay();
      publishStatus(i);
    }

    bool currentDoorOpen = (digitalRead(ch.pinDoor) == HIGH);
    if (currentDoorOpen != ch.isDoorOpen) {
      ch.isDoorOpen = currentDoorOpen;
      if (ch.isDoorOpen) {
        ch.doorOpenedAt = now;
        Serial.printf("[LOCKER %d] Door OPENED\n", ch.lockerId);
      } else {
        ch.doorTimeoutAlert = false;
        Serial.printf("[LOCKER %d] Door CLOSED\n", ch.lockerId);
      }
      refreshDisplay();
      publishStatus(i);
    }

    if (ch.isDoorOpen && !ch.doorTimeoutAlert && (now - ch.doorOpenedAt >= DOOR_TIMEOUT_MS)) {
      ch.doorTimeoutAlert = true;
      Serial.printf("[LOCKER %d] ALERT: DOOR_OPEN_TIMEOUT (>30s)\n", ch.lockerId);
      refreshDisplay();
      publishStatus(i);
    }
  }

  if (shortBeepActive && (long)(now - shortBeepUntil) >= 0) {
    shortBeepActive = false;
    if (!anyAlert()) {
      digitalWrite(PIN_BUZZER, LOW);
    }
  }

  if (anyAlert()) {
    if (now - lastAlarmToggle >= ALARM_TOGGLE_MS) {
      lastAlarmToggle = now;
      alarmToneState = !alarmToneState;
      digitalWrite(PIN_BUZZER, alarmToneState ? HIGH : LOW);
    }
  } else if (!shortBeepActive && alarmToneState) {
    alarmToneState = false;
    digitalWrite(PIN_BUZZER, LOW);
  }

  if (now - lastHeartbeatAt >= HEARTBEAT_INTERVAL_MS) {
    lastHeartbeatAt = now;
    publishAllStatus();
  }
}
