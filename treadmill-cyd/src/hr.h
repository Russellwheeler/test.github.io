// Bluetooth heart-rate strap (standard Heart Rate service 0x180D). Runs in its own FreeRTOS task
// so scanning/connecting never stalls the recorder. Remembers the first strap it pairs with.
#pragma once
#include <NimBLEDevice.h>
#include <Preferences.h>

namespace hr {

static volatile uint16_t bpm = 0;
static volatile uint32_t at = 0;            // millis() of last reading
static volatile bool paused = false;        // stop scanning (e.g. while uploading over WiFi)
static volatile bool doConnect = false;
static volatile bool forgetReq = false;
static NimBLEAddress foundAddr;
static char foundName[32], name[32];
static char saved[20];                      // address of "our" strap, "" = none yet
static NimBLEClient* client = nullptr;
static Preferences* prefs = nullptr;
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;

static NimBLEUUID svcUuid() { return NimBLEUUID((uint16_t)0x180D); }
static NimBLEUUID chrUuid() { return NimBLEUUID((uint16_t)0x2A37); }

class AdvCB : public NimBLEAdvertisedDeviceCallbacks {
  void onResult(NimBLEAdvertisedDevice* d) override {
    if (doConnect || !d->isAdvertisingService(svcUuid())) return;
    if (saved[0] && strcmp(saved, d->getAddress().toString().c_str()) != 0) return;  // someone else's strap
    NimBLEDevice::getScan()->stop();
    foundAddr = d->getAddress();
    strlcpy(foundName, d->haveName() ? d->getName().c_str() : "HR strap", sizeof foundName);
    doConnect = true;
  }
};

static void onNotify(NimBLERemoteCharacteristic*, uint8_t* d, size_t len, bool) {
  if (len < 2) return;
  uint16_t v = ((d[0] & 1) && len >= 3) ? (uint16_t)(d[1] | (d[2] << 8)) : d[1];
  if (v > 0 && v < 250) { bpm = v; at = millis(); }
}

static void onScanEnd(NimBLEScanResults) {}

static void connectFound() {
  if (!client) { client = NimBLEDevice::createClient(); client->setConnectTimeout(5); }
  if (!client->connect(foundAddr)) return;
  NimBLERemoteService* s = client->getService(svcUuid());
  NimBLERemoteCharacteristic* c = s ? s->getCharacteristic(chrUuid()) : nullptr;
  if (!c || !c->canNotify() || !c->subscribe(true, onNotify)) { client->disconnect(); return; }
  if (!saved[0]) { strlcpy(saved, foundAddr.toString().c_str(), sizeof saved); prefs->putString("hrAddr", saved); }
  portENTER_CRITICAL(&mux); memcpy(name, foundName, sizeof name); portEXIT_CRITICAL(&mux);
}

inline bool connected() { return client && client->isConnected(); }
inline bool fresh() { return connected() && millis() - at < 5000; }

static void task(void*) {
  NimBLEScan* scan = NimBLEDevice::getScan();
  uint32_t lastScan = 0;
  for (;;) {
    if (forgetReq) {
      forgetReq = false; saved[0] = 0; prefs->remove("hrAddr");
      if (connected()) client->disconnect();
    }
    if (doConnect) { connectFound(); doConnect = false; }
    if (!connected() && !paused && !scan->isScanning() && millis() - lastScan > 3000) {
      scan->start(5, onScanEnd, false);
      lastScan = millis();
    }
    if (paused && scan->isScanning()) scan->stop();
    vTaskDelay(pdMS_TO_TICKS(200));
  }
}

inline void begin(Preferences& p) {
  prefs = &p;
  strlcpy(saved, p.getString("hrAddr", "").c_str(), sizeof saved);
  NimBLEDevice::init("treadmill-cyd");
  NimBLEScan* scan = NimBLEDevice::getScan();
  scan->setAdvertisedDeviceCallbacks(new AdvCB(), false);
  scan->setActiveScan(true);
  scan->setInterval(100);
  scan->setWindow(99);
  xTaskCreatePinnedToCore(task, "hr", 6144, nullptr, 1, nullptr, 0);
}

inline void forget() { forgetReq = true; }

// Short text for the screen.
inline String status() {
  if (connected()) {
    char n[32];
    portENTER_CRITICAL(&mux); memcpy(n, name, sizeof n); portEXIT_CRITICAL(&mux);
    n[31] = 0; return String(n);
  }
  return saved[0] ? "looking for your strap" : "looking for a strap";
}

}  // namespace hr
