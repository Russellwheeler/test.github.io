// WiFi, clock (NTP) and uploading FIT files to intervals.icu.
// WiFi is only switched on at boot and after a run, so it never competes with the HR strap mid-run.
#pragma once
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <LittleFS.h>
#include <base64.h>
#include <time.h>
#include "config.h"
#include "certs.h"
#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "Copy src/secrets.example.h to src/secrets.h and fill in your WiFi and intervals.icu details"
#endif

namespace net {

inline bool clockSet() { return time(nullptr) > 1700000000; }

inline bool wifiOn(uint32_t timeoutMs = 12000) {
  if (WiFi.status() == WL_CONNECTED) return true;
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < timeoutMs) delay(100);
  if (WiFi.status() != WL_CONNECTED) return false;
  configTzTime(TIMEZONE, "pool.ntp.org", "time.google.com");
  t0 = millis();
  while (!clockSet() && millis() - t0 < 6000) delay(100);
  return true;
}

inline void wifiOff() { WiFi.disconnect(true); WiFi.mode(WIFI_OFF); }

// Seconds to add to UTC for local time at `t`.
inline int32_t tzOffset(time_t t) {
  struct tm g, l; gmtime_r(&t, &g); localtime_r(&t, &l);
  int32_t d = (l.tm_hour - g.tm_hour) * 3600 + (l.tm_min - g.tm_min) * 60;
  int dd = l.tm_yday - g.tm_yday;
  if (dd == 1 || dd < -1) d += 86400; else if (dd == -1 || dd > 1) d -= 86400;
  return d;
}

inline String urlEncode(const String& s) {
  String o; char b[4];
  for (unsigned i = 0; i < s.length(); i++) {
    char c = s[i];
    if (isalnum((unsigned char)c) || c == '-' || c == '_' || c == '.') o += c;
    else { snprintf(b, sizeof b, "%%%02X", (uint8_t)c); o += b; }
  }
  return o;
}

enum Result { OK, NO_WIFI, CONNECT_FAILED, REJECTED, AUTH_FAILED };
static String lastError;

// POST /api/v1/athlete/{id}/activities as multipart/form-data, streaming the file from flash.
inline Result upload(const char* path, const String& name, const String& externalId) {
  if (WiFi.status() != WL_CONNECTED) return NO_WIFI;
  File f = LittleFS.open(path, "r");
  if (!f) { lastError = "file missing"; return REJECTED; }
  WiFiClientSecure c;
  c.setCACert(ROOT_CAS);
  c.setTimeout(20);
  if (!c.connect("intervals.icu", 443)) { lastError = "can't reach intervals.icu"; f.close(); return CONNECT_FAILED; }

  const char* B = "----cydTreadmillBoundary7MA4YWxk";
  String head = String("--") + B + "\r\nContent-Disposition: form-data; name=\"file\"; filename=\"" +
                externalId + ".fit\"\r\nContent-Type: application/octet-stream\r\n\r\n";
  String tail = String("\r\n--") + B + "--\r\n";
  size_t len = head.length() + f.size() + tail.length();
  String auth = base64::encode(String("API_KEY:") + INTERVALS_API_KEY);

  c.print(String("POST /api/v1/athlete/") + INTERVALS_ATHLETE_ID + "/activities?name=" + urlEncode(name) +
          "&external_id=" + urlEncode(externalId) + " HTTP/1.1\r\n" +
          "Host: intervals.icu\r\nAuthorization: Basic " + auth + "\r\n" +
          "Content-Type: multipart/form-data; boundary=" + B + "\r\n" +
          "Content-Length: " + len + "\r\nConnection: close\r\n\r\n");
  c.print(head);
  uint8_t buf[1024];
  while (f.available()) {
    size_t n = f.read(buf, sizeof buf);
    if (!n || c.write(buf, n) != n) { lastError = "upload interrupted"; f.close(); c.stop(); return CONNECT_FAILED; }
  }
  f.close();
  c.print(tail);

  String status = c.readStringUntil('\n');             // "HTTP/1.1 201 Created"
  int code = status.length() > 12 ? status.substring(9, 12).toInt() : 0;
  String body;
  uint32_t t0 = millis();
  while ((c.connected() || c.available()) && millis() - t0 < 5000 && body.length() < 400) {
    if (c.available()) body += (char)c.read(); else delay(10);
  }
  c.stop();
  Serial.printf("intervals.icu: %d\n", code);
  if (code >= 200 && code < 300) return OK;
  if (code == 409) return OK;                          // already uploaded
  int p = body.indexOf("\r\n\r\n");
  String detail = p >= 0 ? body.substring(p + 4, p + 80) : String();
  lastError = "HTTP " + String(code) + " " + detail;
  return (code == 401 || code == 403) ? AUTH_FAILED : REJECTED;
}

}  // namespace net
