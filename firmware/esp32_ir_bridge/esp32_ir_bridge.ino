// ============================================================================
// Barredora OS — Puente IR ESP32 (opcional, recomendado para lazo cerrado)
// ----------------------------------------------------------------------------
// - Aprende los códigos RAW de tu control remoto (sin conocer el protocolo).
// - Los guarda en la memoria flash (Preferences / NVS).
// - Expone una API HTTP local que usa el backend de Barredora OS:
//     POST /ir?action=forward&repeat=1   cabecera X-Auth-Token
//     POST /learn?action=forward         cabecera X-Auth-Token (bloquea hasta 15 s)
//     GET  /status
//
// Librería necesaria (Arduino Library Manager): "IRremoteESP8266" de crankyoldgit.
// Placa: ESP32 Dev Module (o similar). Ver README.md de esta carpeta.
// ============================================================================

#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include <IRremoteESP8266.h>
#include <IRsend.h>
#include <IRrecv.h>
#include <IRutils.h>

#include "secrets.h"

#ifndef IR_LED_PIN
#define IR_LED_PIN 4
#endif
#ifndef IR_RECV_PIN
#define IR_RECV_PIN 15
#endif

static const uint16_t kCarrierHz = 38;
static const uint16_t kCaptureBufferSize = 1024;
static const uint8_t kCaptureTimeoutMs = 15;
static const uint16_t kRawMax = 512;        // Máximo de marcas/pausas por código
static const uint32_t kLearnTimeoutMs = 15000;

static const char* ACTIONS[] = {
    "forward", "backward", "turn_left", "turn_right",
    "pause", "dock", "auto", "spot", "edge"
};
static const int ACTION_COUNT = sizeof(ACTIONS) / sizeof(ACTIONS[0]);

struct RawCode {
  uint16_t len;
  uint16_t data[kRawMax];
};

IRsend irsend(IR_LED_PIN);
IRrecv irrecv(IR_RECV_PIN, kCaptureBufferSize, kCaptureTimeoutMs, true);
decode_results results;

WebServer server(80);
Preferences prefs;
RawCode codes[ACTION_COUNT];
bool learning = false;

int actionIndex(const String& action) {
  for (int i = 0; i < ACTION_COUNT; i++) {
    if (action == ACTIONS[i]) return i;
  }
  return -1;
}

String prefKey(int index) {
  return String("code_") + String(index);
}

void loadCodes() {
  prefs.begin("barredora", true);
  for (int i = 0; i < ACTION_COUNT; i++) {
    String key = prefKey(i);
    codes[i].len = 0;
    if (prefs.getBytesLength(key.c_str()) == sizeof(RawCode)) {
      RawCode tmp;
      prefs.getBytes(key.c_str(), &tmp, sizeof(tmp));
      if (tmp.len <= kRawMax) {
        memcpy(&codes[i], &tmp, sizeof(RawCode));
      }
    }
  }
  prefs.end();
}

void saveCode(int index) {
  prefs.begin("barredora", false);
  prefs.putBytes(prefKey(index).c_str(), &codes[index], sizeof(RawCode));
  prefs.end();
}

bool authorized() {
  if (strlen(AUTH_TOKEN) == 0) return true;
  return server.header("X-Auth-Token") == String(AUTH_TOKEN);
}

void sendUnauthorized() {
  server.send(401, "application/json", "{\"ok\":false,\"error\":\"unauthorized\"}");
}

// ------------------------------------------------------------------- /status
void handleStatus() {
  if (!authorized()) { sendUnauthorized(); return; }
  String json = "{\"ok\":true,\"ip\":\"" + WiFi.localIP().toString() + "\",\"actions\":[";
  for (int i = 0; i < ACTION_COUNT; i++) {
    if (i > 0) json += ",";
    json += "\"" + String(ACTIONS[i]) + "\"";
  }
  json += "],\"learned\":[";
  for (int i = 0; i < ACTION_COUNT; i++) {
    if (i > 0) json += ",";
    json += (codes[i].len > 0) ? "true" : "false";
  }
  json += "],\"lengths\":[";
  for (int i = 0; i < ACTION_COUNT; i++) {
    if (i > 0) json += ",";
    json += String(codes[i].len);
  }
  json += "]}";
  server.send(200, "application/json", json);
}

// ----------------------------------------------------------------------- /ir
void handleSend() {
  if (!authorized()) { sendUnauthorized(); return; }
  if (!server.hasArg("action")) {
    server.send(400, "application/json", "{\"ok\":false,\"error\":\"missing action\"}");
    return;
  }
  int index = actionIndex(server.arg("action"));
  if (index < 0) {
    server.send(404, "application/json", "{\"ok\":false,\"error\":\"unknown action\"}");
    return;
  }
  if (codes[index].len == 0) {
    server.send(404, "application/json", "{\"ok\":false,\"error\":\"code not learned\"}");
    return;
  }
  int repeat = server.hasArg("repeat") ? server.arg("repeat").toInt() : 1;
  if (repeat < 1) repeat = 1;
  if (repeat > 5) repeat = 5;
  for (int r = 0; r < repeat; r++) {
    irsend.sendRaw(codes[index].data, codes[index].len, kCarrierHz);
    delay(90);
  }
  irrecv.enableIRIn();
  server.send(200, "application/json", "{\"ok\":true}");
}

// -------------------------------------------------------------------- /learn
void handleLearn() {
  if (!authorized()) { sendUnauthorized(); return; }
  if (learning) {
    server.send(409, "application/json", "{\"ok\":false,\"error\":\"busy learning\"}");
    return;
  }
  if (!server.hasArg("action")) {
    server.send(400, "application/json", "{\"ok\":false,\"error\":\"missing action\"}");
    return;
  }
  int index = actionIndex(server.arg("action"));
  if (index < 0) {
    server.send(404, "application/json", "{\"ok\":false,\"error\":\"unknown action\"}");
    return;
  }
  uint32_t timeoutMs = server.hasArg("timeout_ms") ? (uint32_t)server.arg("timeout_ms").toInt() : kLearnTimeoutMs;
  if (timeoutMs < 3000) timeoutMs = 3000;
  if (timeoutMs > 30000) timeoutMs = 30000;

  learning = true;
  irrecv.enableIRIn();
  irrecv.resume();

  bool got = false;
  uint32_t deadline = millis() + timeoutMs;
  while (millis() < deadline) {
    if (irrecv.decode(&results)) {
      uint16_t rawLen = (results.rawlen > 1) ? (uint16_t)(results.rawlen - 1) : 0;
      if (rawLen >= 8 && rawLen <= kRawMax) {
        for (uint16_t i = 0; i < rawLen; i++) {
          uint32_t tickValue = (uint32_t)results.rawbuf[i + 1] * kRawTick;
          codes[index].data[i] = (uint16_t)min(tickValue, (uint32_t)65535);
        }
        codes[index].len = rawLen;
        saveCode(index);
        got = true;
        irrecv.resume();
        break;
      }
      irrecv.resume();
    }
    delay(5);
  }
  learning = false;

  if (got) {
    String json = "{\"ok\":true,\"action\":\"" + String(ACTIONS[index]) + "\",\"length\":" + String(codes[index].len) + "}";
    server.send(200, "application/json", json);
  } else {
    server.send(408, "application/json", "{\"ok\":false,\"error\":\"timeout: no IR code received\"}");
  }
}

// ---------------------------------------------------------------------- setup
void setup() {
  Serial.begin(115200);
  delay(200);
  loadCodes();

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("Conectando a WiFi");
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 25000) {
    delay(400);
    Serial.print(".");
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("Puente IR listo en http://");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println("No se pudo conectar al WiFi. Reinicia el ESP32.");
  }

  server.on("/status", HTTP_GET, handleStatus);
  server.on("/ir", HTTP_POST, handleSend);
  server.on("/learn", HTTP_POST, handleLearn);
  server.onNotFound([]() {
    server.send(404, "application/json", "{\"ok\":false,\"error\":\"not found\"}");
  });
  server.begin();

  irrecv.enableIRIn();
}

void loop() {
  server.handleClient();
  if (!learning && irrecv.decode(&results)) {
    irrecv.resume();  // descarta ruido IR mientras no se está aprendiendo
  }
  delay(2);
}
