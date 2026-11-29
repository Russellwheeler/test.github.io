// Treadmill recorder for the ESP32 "Cheap Yellow Display" (ESP32-2432S028R).
//  - belt speed from a pulse sensor, incline from an MPU-6050, heart rate from a BLE strap
//  - starts recording when the belt moves, pauses when it stops, finishes after AUTO_FINISH_MIN
//  - saves a FIT file and uploads it to intervals.icu over WiFi (retries later if offline)
#include <Arduino.h>
#include <LittleFS.h>
#include <Preferences.h>
#include <vector>
#include "config.h"
#include "lgfx_cyd.h"
#include "fit_builder.h"
#include "sensors.h"
#include "hr.h"
#include "net.h"

static LGFX lcd;
static Preferences prefs;

// ------------------------------------------------------------------ colours (RGB565)
static constexpr uint16_t rgb(uint8_t r, uint8_t g, uint8_t b) {
  return (uint16_t)(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
}
static constexpr uint16_t C_BG = rgb(15, 17, 21), C_PANEL = rgb(28, 31, 40), C_BTN = rgb(44, 49, 60),
  C_TEXT = rgb(238, 241, 246), C_MUTED = rgb(142, 151, 168), C_ACCENT = rgb(46, 230, 166),
  C_REC = rgb(255, 90, 95), C_WARN = rgb(245, 197, 66), C_INC = rgb(180, 107, 255), C_DARK = rgb(6, 43, 31);

// ------------------------------------------------------------------ state
enum State { IDLE, RUNNING, PAUSED };
enum Screen { MAIN, SETUP };
static State state = IDLE;
static Screen screen = MAIN;
static bool mph = DEFAULT_MPH;

static float curSpeed = 0;            // m/s
static float curGrade = 0;            // %
static File raw;                      // current run's sample file
static fit::Stats live;               // totals for the current/last run
static uint32_t runStartMs = 0, basePulses = 0, lastSampleMs = 0;
static uint32_t moveSince = 0, movePulses = 0, stopSince = 0, pausedAt = 0;
static uint32_t runStartUnix = 0;
static String fixPath;                // queued run whose start time is still unknown (clock not set)
static uint32_t fixStartMs = 0;

static String msg; static uint16_t msgColor = C_TEXT; static uint32_t msgUntil = 0;
static int pending = 0;               // runs waiting to upload

static void say(const String& m, uint16_t color = C_TEXT, uint32_t ms = 15000) {
  msg = m; msgColor = color; msgUntil = millis() + ms;
}

// ------------------------------------------------------------------ helpers
static float toUnits(float kmh) { return mph ? kmh / 1.609344f : kmh; }
static const char* speedUnit() { return mph ? "mph" : "km/h"; }
static String fmtTime(uint32_t s) {
  char b[16];
  if (s >= 3600) snprintf(b, sizeof b, "%u:%02u:%02u", s / 3600, (s / 60) % 60, s % 60);
  else snprintf(b, sizeof b, "%u:%02u", s / 60, s % 60);
  return b;
}
static String fmt1(float v) { char b[12]; snprintf(b, sizeof b, "%.1f", v); return b; }

struct FileIn : fit::In {
  File& f; explicit FileIn(File& f) : f(f) {}
  size_t read(void* p, size_t n) override { return f.read((uint8_t*)p, n); }
};
struct FileOut : fit::Out {
  File& f; explicit FileOut(File& f) : f(f) {}
  bool write(const void* p, size_t n) override { return f.write((const uint8_t*)p, n) == n; }
  bool seek(uint32_t pos) override { return f.seek(pos); }
  size_t read(void* p, size_t n) override { return f.read((uint8_t*)p, n); }
};

static std::vector<String> pendingRuns() {
  std::vector<String> v;
  File dir = LittleFS.open("/runs");
  if (!dir || !dir.isDirectory()) return v;
  for (File e = dir.openNextFile(); e; e = dir.openNextFile()) { v.push_back(String(e.path())); e.close(); }
  return v;
}

// ------------------------------------------------------------------ drawing
struct Field { int16_t x, y, w, h; String last; };
static Field fStatus{4, 2, 200, 18}, fHr{206, 2, 110, 18}, fSpeed{4, 40, 196, 74}, fInc{204, 40, 112, 40},
  fPace{204, 90, 112, 22}, fTime{4, 140, 76, 30}, fDist{84, 140, 76, 30}, fBpm{164, 140, 74, 30},
  fKcal{242, 140, 74, 30}, fBtn{0, 0, 0, 0};

// Redraws a field only when its text changes (no flicker, no full-screen sprite needed).
static void drawField(Field& f, const String& text, const lgfx::IFont* font, float size, uint16_t color,
                      uint16_t bg, lgfx::textdatum_t datum, bool force = false) {
  if (!force && text == f.last) return;
  f.last = text;
  lcd.fillRect(f.x, f.y, f.w, f.h, bg);
  lcd.setFont(font); lcd.setTextSize(size); lcd.setTextColor(color, bg); lcd.setTextDatum(datum);
  int16_t x = datum == lgfx::textdatum_t::top_right ? f.x + f.w - 2
            : datum == lgfx::textdatum_t::top_center ? f.x + f.w / 2 : f.x + 2;
  lcd.drawString(text, x, f.y);
}

struct Btn { int16_t x, y, w, h; const char* id; };
static Btn bSetup{4, 190, 92, 46, "setup"}, bFinish{102, 190, 214, 46, "finish"};
static Btn bBack{236, 4, 80, 32, "back"}, bSlower{72, 44, 40, 36, "cal-"}, bFaster{186, 44, 40, 36, "cal+"},
  bCal{232, 44, 84, 36, "cal"}, bZero{72, 108, 100, 36, "zero"}, bFlip{178, 108, 66, 36, "flip"},
  bForget{232, 156, 84, 32, "forget"}, bUnits{4, 200, 96, 36, "units"}, bUpload{106, 200, 120, 36, "upload"},
  bTouch{232, 200, 84, 36, "touch"};

static bool hit(const Btn& b, int x, int y) { return x >= b.x && x < b.x + b.w && y >= b.y && y < b.y + b.h; }
static void drawBtn(const Btn& b, const String& label, uint16_t bg = C_BTN, uint16_t fg = C_TEXT) {
  lcd.fillRoundRect(b.x, b.y, b.w, b.h, 8, bg);
  lcd.setFont(&lgfx::fonts::Font2); lcd.setTextSize(1);
  lcd.setTextColor(fg, bg); lcd.setTextDatum(lgfx::textdatum_t::middle_center);
  lcd.drawString(label, b.x + b.w / 2, b.y + b.h / 2);
}

static void drawLabel(const char* t, int x, int y, uint16_t c = C_MUTED) {
  lcd.setFont(&lgfx::fonts::Font2); lcd.setTextSize(1); lcd.setTextColor(c, C_BG);
  lcd.setTextDatum(lgfx::textdatum_t::top_left); lcd.drawString(t, x, y);
}

static void drawMainStatic() {
  lcd.fillScreen(C_BG);
  lcd.fillRect(0, 0, 320, 22, C_PANEL);
  drawLabel(speedUnit(), 8, 26);
  drawLabel("incline %", 252, 26);
  lcd.fillRoundRect(2, 120, 316, 62, 8, C_PANEL);
  const char* labels[] = {"TIME", mph ? "MILES" : "KM", "BPM", "KCAL"};
  for (int i = 0; i < 4; i++) {
    lcd.setFont(&lgfx::fonts::Font0); lcd.setTextColor(C_MUTED, C_PANEL);
    lcd.setTextDatum(lgfx::textdatum_t::top_center); lcd.drawString(labels[i], 42 + i * 79, 126);
  }
  for (Field* f : {&fStatus, &fHr, &fSpeed, &fInc, &fPace, &fTime, &fDist, &fBpm, &fKcal, &fBtn}) f->last = "\x01";
  drawBtn(bSetup, "Setup");
}

static void renderMain() {
  uint32_t now = millis();
  String st; uint16_t sc = C_TEXT;
  if (state == RUNNING) { st = "Recording"; sc = C_REC; }
  else if (state == PAUSED) {
    uint32_t left = AUTO_FINISH_MIN * 60 - (now - pausedAt) / 1000;
    st = "Paused - saves in " + fmtTime(left); sc = C_WARN;
  } else if (now < msgUntil) { st = msg; sc = msgColor; }
  else st = pending ? String(pending) + " run(s) waiting to upload" : "Ready - start the belt";
  drawField(fStatus, st, &lgfx::fonts::Font2, 1, sc, C_PANEL, lgfx::textdatum_t::top_left);
  String h = "HR off";
  if (hr::fresh()) h = "HR " + String((int)hr::bpm);
  else if (hr::connected()) h = "HR ...";
  drawField(fHr, h, &lgfx::fonts::Font2, 1, hr::fresh() ? C_REC : C_MUTED, C_PANEL, lgfx::textdatum_t::top_right);

  float kmh = curSpeed * 3.6f;
  drawField(fSpeed, fmt1(toUnits(kmh)), &lgfx::fonts::Font7, 1.5f, C_TEXT, C_BG, lgfx::textdatum_t::top_left);
  drawField(fInc, incline::present ? fmt1(curGrade) : String("--"), &lgfx::fonts::FreeSansBold24pt7b, 1, C_INC, C_BG,
            lgfx::textdatum_t::top_right);
  String pace = "--";
  if (kmh > 1) { uint32_t s = (uint32_t)(3600.0f / toUnits(kmh)); pace = fmtTime(s) + (mph ? " /mi" : " /km"); }
  drawField(fPace, pace, &lgfx::fonts::FreeSans9pt7b, 1, C_ACCENT, C_BG, lgfx::textdatum_t::top_right);

  const lgfx::IFont* tf = &lgfx::fonts::FreeSansBold12pt7b;
  drawField(fTime, fmtTime(live.samples), tf, 1, C_TEXT, C_PANEL, lgfx::textdatum_t::top_center);
  char d[12]; snprintf(d, sizeof d, "%.2f", live.distCm / 100000.0f / (mph ? 1.609344f : 1));
  drawField(fDist, d, tf, 1, C_TEXT, C_PANEL, lgfx::textdatum_t::top_center);
  drawField(fBpm, hr::fresh() ? String((int)hr::bpm) : String("--"), tf, 1, C_TEXT, C_PANEL, lgfx::textdatum_t::top_center);
  drawField(fKcal, String((int)live.kcal), tf, 1, C_TEXT, C_PANEL, lgfx::textdatum_t::top_center);

  String bl = state != IDLE ? "Hold: finish & upload" : pending ? "Upload now" : "Start the belt to record";
  if (bl != fBtn.last) {
    fBtn.last = bl;
    bool active = state != IDLE || pending;
    drawBtn(bFinish, bl, active ? (state != IDLE ? C_REC : C_ACCENT) : C_PANEL,
            active ? (state != IDLE ? C_TEXT : C_DARK) : C_MUTED);
  }
}

// Shows a status line immediately (used while blocking on WiFi/upload).
static void showNow(const String& m, uint16_t c = C_TEXT) {
  say(m, c);
  if (screen != MAIN) { screen = MAIN; drawMainStatic(); }
  drawField(fStatus, m, &lgfx::fonts::Font2, 1, c, C_PANEL, lgfx::textdatum_t::top_left, true);
}

// ------------------------------------------------------------------ setup screen
static float calKmh = 10.0f;           // known console speed for calibration (km/h)
static uint32_t calStartMs = 0, calStartPulses = 0;
static Field sCal{4, 84, 312, 18}, sCalSpeed{114, 52, 70, 22}, sInc{252, 116, 64, 22}, sHr{4, 164, 226, 18};

static void drawSetupStatic() {
  lcd.fillScreen(C_BG);
  lcd.setFont(&lgfx::fonts::FreeSansBold12pt7b); lcd.setTextColor(C_TEXT, C_BG);
  lcd.setTextDatum(lgfx::textdatum_t::top_left); lcd.drawString("Setup", 6, 8);
  drawBtn(bBack, "Done", C_ACCENT, C_DARK);
  drawLabel("Speed", 6, 54); drawBtn(bSlower, "-"); drawBtn(bFaster, "+"); drawBtn(bCal, "Calibrate");
  drawLabel("Incline", 6, 118); drawBtn(bZero, "Set as 0 %"); drawBtn(bFlip, "Flip");
  drawLabel("Heart rate strap", 6, 146); drawBtn(bForget, "Forget");
  drawBtn(bUnits, mph ? "Units: mph" : "Units: km/h");
  drawBtn(bUpload, "Upload now (" + String(pending) + ")");
  drawBtn(bTouch, "Touch cal");
  for (Field* f : {&sCal, &sCalSpeed, &sInc, &sHr}) f->last = "\x01";
}

static void renderSetup() {
  drawField(sCalSpeed, fmt1(toUnits(calKmh)) + " " + speedUnit(), &lgfx::fonts::Font2, 1, C_TEXT, C_BG,
            lgfx::textdatum_t::top_center);
  String c;
  if (calStartMs) {
    uint32_t left = 20 - (millis() - calStartMs) / 1000;
    c = "Measuring... keep the belt at " + fmt1(toUnits(calKmh)) + " " + speedUnit() + " (" + left + "s)";
  } else {
    char b[80];
    snprintf(b, sizeof b, "%.4f m/pulse  now %.1f pulses/s = %.1f %s", speed::mPerPulse, speed::pulseRate(),
             toUnits(curSpeed * 3.6f), speedUnit());
    c = b;
  }
  drawField(sCal, c, &lgfx::fonts::Font0, 1, C_MUTED, C_BG, lgfx::textdatum_t::top_left);
  String incTxt = incline::present ? fmt1(curGrade) + "%" : String("none");
  drawField(sInc, incTxt, &lgfx::fonts::Font2, 1, C_INC, C_BG,
            lgfx::textdatum_t::top_right);
  String hrTxt = hr::status();
  if (hr::fresh()) hrTxt += "  " + String((int)hr::bpm) + " bpm";
  drawField(sHr, hrTxt, &lgfx::fonts::Font2, 1,
            C_TEXT, C_BG, lgfx::textdatum_t::top_left);
}

static void openScreen(Screen s) {
  screen = s;
  if (s == MAIN) drawMainStatic(); else drawSetupStatic();
}

// ------------------------------------------------------------------ uploads
static void patchStartTime(const String& path, uint32_t startUnix) {
  File f = LittleFS.open(path, "r+");
  if (!f) return;
  fit::RawHeader h{fit::RAW_MAGIC, startUnix, {0, 0}};
  f.seek(0); f.write((const uint8_t*)&h, sizeof h); f.close();
}

static void uploadPending() {
  std::vector<String> runs = pendingRuns();
  pending = runs.size();
  if (runs.empty()) return;
  hr::paused = true;
  showNow("Connecting to WiFi...", C_WARN);
  if (!net::wifiOn()) { hr::paused = false; net::wifiOff(); say("No WiFi - will upload later", C_WARN); return; }
  if (fixPath.length() && net::clockSet()) {
    patchStartTime(fixPath, time(nullptr) - (millis() - fixStartMs) / 1000);
    fixPath = "";
  }
  int done = 0; String err;
  for (const String& path : runs) {
    File in = LittleFS.open(path, "r");
    fit::RawHeader h{};
    if (!in || in.read((uint8_t*)&h, sizeof h) != sizeof h || h.magic != fit::RAW_MAGIC) {
      if (in) in.close();
      LittleFS.remove(path); continue;                // not one of ours / empty
    }
    if (!h.startUnix) {
      if (!net::clockSet()) { in.close(); err = "clock not set"; continue; }
      // Run recorded before the clock was ever set and the CYD rebooted since: best guess.
      uint32_t n = (in.size() - sizeof h) / sizeof(fit::Sample);
      h.startUnix = time(nullptr) - n - 600;
    }
    showNow("Uploading run " + String(done + 1) + " of " + String(runs.size()) + "...", C_WARN);
    File out = LittleFS.open("/out.fit", "w+");
    FileIn fi(in); FileOut fo(out); fit::Stats st;
    bool built = out && fit::Builder(fo).build(fi, h.startUnix, BODY_WEIGHT_KG, net::tzOffset(h.startUnix),
                                                (uint32_t)ESP.getEfuseMac(), st);
    in.close(); if (out) out.close();
    if (!built) { LittleFS.remove(path); LittleFS.remove("/out.fit"); continue; }
    net::Result r = net::upload("/out.fit", ACTIVITY_NAME, "cyd-" + String(h.startUnix));
    LittleFS.remove("/out.fit");
    if (r == net::OK) { LittleFS.remove(path); done++; }
    else { err = net::lastError; if (r == net::AUTH_FAILED) { err = "API key rejected"; break; } }
  }
  net::wifiOff();
  hr::paused = false;
  pending = pendingRuns().size();
  if (pending == 0) say("Uploaded to intervals.icu", C_ACCENT, 60000);
  else say("Upload failed (" + err + ") - will retry", C_REC, 60000);
  Serial.println(msg);
}

// ------------------------------------------------------------------ recording
static uint32_t distCmNow() { return (uint32_t)((speed::pulses() - basePulses) * speed::mPerPulse * 100.0f); }

static void recordSample() {
  uint32_t t = (millis() - runStartMs) / 1000;
  if (live.samples && t <= live.lastT) return;
  float g = curGrade; if (g > 40) g = 40; if (g < -40) g = -40;
  fit::Sample s{t, distCmNow(), (uint16_t)(curSpeed * 1000), (int16_t)lroundf(g * 100),
                (uint8_t)(hr::fresh() ? hr::bpm : 0), 0, 0};
  raw.write((const uint8_t*)&s, sizeof s);
  live.add(s, BODY_WEIGHT_KG);
  if (live.samples % 10 == 0) raw.flush();          // survive a power cut with at most 10 s lost
}

static void startRun() {
  runStartMs = moveSince; basePulses = movePulses;
  runStartUnix = net::clockSet() ? time(nullptr) - (millis() - runStartMs) / 1000 : 0;
  raw = LittleFS.open("/run.raw", "w");
  fit::RawHeader h{fit::RAW_MAGIC, runStartUnix, {0, 0}};
  raw.write((const uint8_t*)&h, sizeof h);
  live = fit::Stats();
  state = RUNNING; stopSince = 0;
  lastSampleMs = millis();
  recordSample();
  Serial.println("run started");
}

static void finishRun() {
  raw.close();
  state = IDLE; moveSince = 0;
  if (live.samples < MIN_RUN_SECONDS) { LittleFS.remove("/run.raw"); say("Too short - not saved", C_WARN); return; }
  uint32_t no = prefs.getUInt("runNo", 0) + 1; prefs.putUInt("runNo", no);
  String path = "/runs/run" + String(no) + ".raw";
  LittleFS.rename("/run.raw", path);
  if (!runStartUnix) { fixPath = path; fixStartMs = runStartMs; }
  pending = pendingRuns().size();
  Serial.printf("run saved: %u s, %.2f km\n", live.samples, live.distCm / 100000.0f);
  uploadPending();
}

static void updateState(uint32_t now) {
  bool moving = curSpeed * 3.6f > START_SPEED_KMH;
  switch (state) {
    case IDLE:
      if (!moving) { moveSince = 0; break; }
      if (!moveSince) { moveSince = now; movePulses = speed::pulses(); }
      if (now - moveSince >= START_DELAY_S * 1000UL) startRun();
      break;
    case RUNNING:
      if (moving) { stopSince = 0; break; }
      if (!stopSince) stopSince = now;
      if (now - stopSince >= PAUSE_DELAY_S * 1000UL) { state = PAUSED; pausedAt = stopSince; }
      break;
    case PAUSED:
      if (moving) { state = RUNNING; stopSince = 0; lastSampleMs = now; }
      else if (now - pausedAt >= AUTO_FINISH_MIN * 60000UL) finishRun();
      break;
  }
}

// ------------------------------------------------------------------ touch
static bool wasTouched = false;
static uint32_t holdStart = 0;

static void calibrateTouch() {
  uint16_t cal[8];
  lcd.fillScreen(C_BG);
  lcd.setFont(&lgfx::fonts::Font2); lcd.setTextColor(C_TEXT, C_BG);
  lcd.setTextDatum(lgfx::textdatum_t::middle_center);
  lcd.drawString("Touch each corner arrow", 160, 120);
  lcd.calibrateTouch(cal, C_ACCENT, C_BG, 14);
  prefs.putBytes("tcal", cal, sizeof cal);
}

static void onTap(int x, int y) {
  if (screen == MAIN) {
    if (hit(bSetup, x, y)) openScreen(SETUP);
    else if (hit(bFinish, x, y) && state == IDLE && pending) uploadPending();
    return;
  }
  if (hit(bBack, x, y)) { openScreen(MAIN); return; }
  const float step = mph ? 0.804672f : 0.5f;          // 0.5 mph or 0.5 km/h
  if (hit(bSlower, x, y)) { calKmh -= step; if (calKmh < 2) calKmh = 2; }
  else if (hit(bFaster, x, y)) { calKmh += step; if (calKmh > 25) calKmh = 25; }
  else if (hit(bCal, x, y) && !calStartMs) { calStartMs = millis(); calStartPulses = speed::pulses(); }
  else if (hit(bZero, x, y) && incline::present) {
    incline::zeroDeg = incline::rawDeg(); prefs.putFloat("incZero", incline::zeroDeg);
  } else if (hit(bFlip, x, y)) { incline::flip = !incline::flip; prefs.putBool("incFlip", incline::flip); }
  else if (hit(bForget, x, y)) hr::forget();
  else if (hit(bUnits, x, y)) { mph = !mph; prefs.putBool("mph", mph); drawSetupStatic(); }
  else if (hit(bUpload, x, y)) { if (state == IDLE) uploadPending(); }
  else if (hit(bTouch, x, y)) { calibrateTouch(); drawSetupStatic(); }
}

static void handleTouch(uint32_t now) {
  int32_t x, y;
  bool touched = lcd.getTouch(&x, &y) > 0;
  if (touched && !wasTouched) { holdStart = now; onTap(x, y); }
  // Finishing a run needs a 1.5 s hold so a sweaty brush of the screen can't end it.
  if (touched && screen == MAIN && state != IDLE && hit(bFinish, x, y)) {
    uint32_t held = now - holdStart;
    lcd.fillRect(bFinish.x + 6, bFinish.y + bFinish.h - 6, (bFinish.w - 12) * (held < 1500 ? held : 1500) / 1500, 3,
                 C_TEXT);
    if (held >= 1500) { finishRun(); fBtn.last = ""; touched = false; while (lcd.getTouch(&x, &y)) delay(10); }
  } else if (wasTouched && !touched && screen == MAIN) fBtn.last = "";   // redraw (clears progress bar)
  wasTouched = touched;
}

// ------------------------------------------------------------------ setup / loop
void setup() {
  Serial.begin(115200);
  prefs.begin("treadmill", false);
  mph = prefs.getBool("mph", DEFAULT_MPH);
  speed::mPerPulse = prefs.getFloat("mpp", DEFAULT_M_PER_PULSE);
  incline::zeroDeg = prefs.getFloat("incZero", 0);
  incline::flip = prefs.getBool("incFlip", false);

  lcd.init(); lcd.setRotation(1); lcd.setBrightness(200);
  lcd.fillScreen(C_BG);
  lcd.setFont(&lgfx::fonts::FreeSansBold12pt7b); lcd.setTextColor(C_TEXT, C_BG);
  lcd.setTextDatum(lgfx::textdatum_t::middle_center); lcd.drawString("Treadmill recorder", 160, 100);
  lcd.setFont(&lgfx::fonts::Font2); lcd.setTextColor(C_MUTED, C_BG);
  lcd.drawString("touch the screen now to recalibrate touch", 160, 140);
  uint16_t cal[8];
  bool haveCal = prefs.getBytes("tcal", cal, sizeof cal) == sizeof cal;
  int32_t tx, ty; bool touchNow = false;
  for (int i = 0; i < 30 && !touchNow; i++) { touchNow = lcd.getTouch(&tx, &ty) > 0; delay(50); }
  if (haveCal && !touchNow) lcd.setTouchCalibrate(cal); else calibrateTouch();

  if (!LittleFS.begin(true)) Serial.println("LittleFS mount failed");
  if (!LittleFS.exists("/runs")) LittleFS.mkdir("/runs");
  // A run interrupted by a power cut or reset: keep it if it's long enough.
  if (LittleFS.exists("/run.raw")) {
    File f = LittleFS.open("/run.raw", "r");
    size_t n = f ? (f.size() - sizeof(fit::RawHeader)) / sizeof(fit::Sample) : 0;
    if (f) f.close();
    if (n >= MIN_RUN_SECONDS) {
      uint32_t no = prefs.getUInt("runNo", 0) + 1; prefs.putUInt("runNo", no);
      LittleFS.rename("/run.raw", "/runs/run" + String(no) + ".raw");
    } else LittleFS.remove("/run.raw");
  }

  speed::begin();
  incline::begin();
  hr::begin(prefs);
  openScreen(MAIN);

  pending = pendingRuns().size();
  if (pending) uploadPending();
  else {                                    // still sync the clock so new runs get the right time
    showNow("Setting the clock...", C_WARN);
    if (net::wifiOn()) say(net::clockSet() ? "Ready" : "Couldn't set clock", C_TEXT, 3000);
    else say("No WiFi (runs will be saved and uploaded later)", C_WARN);
    net::wifiOff();
  }
}

void loop() {
  uint32_t now = millis();
  incline::update();

  static uint32_t lastTick = 0;
  if (now - lastTick >= 250) {
    lastTick = now;
    curSpeed = speed::metersPerSecond();
    curGrade = incline::percent();
    updateState(now);
    if (calStartMs && now - calStartMs >= 20000) {        // speed calibration finished
      float rate = (speed::pulses() - calStartPulses) / ((now - calStartMs) / 1000.0f);
      calStartMs = 0;
      if (rate > 0.5f) {
        speed::mPerPulse = calKmh / 3.6f / rate; prefs.putFloat("mpp", speed::mPerPulse);
        say("Speed calibrated", C_ACCENT, 5000);
      } else say("No pulses - is the belt moving and the sensor wired?", C_REC);
    }
    if (screen == MAIN) renderMain(); else renderSetup();
  }

  if (state == RUNNING && now - lastSampleMs >= 1000) {
    lastSampleMs = now - lastSampleMs > 2000 ? now : lastSampleMs + 1000;
    recordSample();
  }

  handleTouch(now);
  delay(5);
}
