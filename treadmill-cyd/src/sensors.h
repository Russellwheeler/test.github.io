// Belt speed from a pulse sensor (reed switch / hall / optical) and deck incline from an MPU-6050.
#pragma once
#include <Arduino.h>
#include <Wire.h>
#include "config.h"

// ------------------------------------------------------------------ speed
namespace speed {

static volatile uint32_t times[64];      // micros() of the last 64 pulses
static volatile uint32_t count = 0;      // total pulses since boot
static volatile uint32_t lastUs = 0;
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static float mPerPulse = DEFAULT_M_PER_PULSE;

static void IRAM_ATTR onPulse() {
  uint32_t now = micros();
  if (now - lastUs < SPEED_DEBOUNCE_US) return;
  lastUs = now;
  portENTER_CRITICAL_ISR(&mux);
  times[count & 63] = now;
  count++;
  portEXIT_CRITICAL_ISR(&mux);
}

inline void begin() {
  pinMode(SPEED_PIN, INPUT);              // IO35: external pull-up required
  attachInterrupt(digitalPinToInterrupt(SPEED_PIN), onPulse, SPEED_EDGE);
}

inline uint32_t pulses() {
  portENTER_CRITICAL(&mux); uint32_t c = count; portEXIT_CRITICAL(&mux);
  return c;
}

// Pulses per second averaged over up to the last 2 s (0 when the belt is stopped).
inline float pulseRate() {
  uint32_t t[64], n, now;
  portENTER_CRITICAL(&mux);
  n = count;
  for (int i = 0; i < 64; i++) t[i] = times[i];
  now = micros();                         // after copying, so no pulse is newer than now
  portEXIT_CRITICAL(&mux);
  if (n < 2) return 0;
  uint32_t last = t[(n - 1) & 63], prev = t[(n - 2) & 63];
  uint32_t period = last - prev;
  uint32_t stale = period * 2 > 2000000 ? period * 2 : 2000000;
  if (period > 3000000 || now - last > stale) return 0;   // stopped
  uint32_t k = 1, maxK = n - 1 < 60 ? n - 1 : 60;
  while (k < maxK && last - t[(n - 2 - k) & 63] <= 2000000) k++;
  uint32_t span = last - t[(n - 1 - k) & 63];
  return span ? k * 1e6f / span : 0;
}

inline float metersPerSecond() { return pulseRate() * mPerPulse; }

}  // namespace speed

// ------------------------------------------------------------------ incline
namespace incline {

static bool present = false;
static float ax = 0, ay = 0, az = 1;      // low-passed gravity vector (g)
static float zeroDeg = 0;
static bool flip = false;
static uint32_t lastMs = 0;

inline bool writeReg(uint8_t reg, uint8_t v) {
  Wire.beginTransmission(MPU_ADDR); Wire.write(reg); Wire.write(v);
  return Wire.endTransmission() == 0;
}

inline void begin() {
  Wire.begin(I2C_SDA, I2C_SCL, 400000);
  present = writeReg(0x6B, 0x00)          // wake up
         && writeReg(0x1A, 0x06)          // on-chip low-pass ~5 Hz (kills footstrike vibration)
         && writeReg(0x1C, 0x00);         // +-2 g
}

// Call often (~50 Hz). Smooths heavily: the deck shakes when you run on it.
inline void update() {
  uint32_t now = millis();
  if (!present || now - lastMs < 20) return;
  float dt = (now - lastMs) / 1000.0f; lastMs = now;
  Wire.beginTransmission(MPU_ADDR); Wire.write(0x3B);
  if (Wire.endTransmission(false) != 0 || Wire.requestFrom(MPU_ADDR, 6) != 6) return;
  int16_t r[3];
  for (int i = 0; i < 3; i++) { int hi = Wire.read(), lo = Wire.read(); r[i] = (int16_t)((hi << 8) | lo); }
  float k = dt / 2.0f; if (k > 1) k = 1;   // ~2 s time constant
  ax += (r[0] / 16384.0f - ax) * k;
  ay += (r[1] / 16384.0f - ay) * k;
  az += (r[2] / 16384.0f - az) * k;
}

// Tilt of the deck along the belt, in degrees, before zero/flip.
inline float rawDeg() {
  float along = INCLINE_AXIS ? ay : ax, side = INCLINE_AXIS ? ax : ay;
  return atan2f(along, sqrtf(side * side + az * az)) * 180.0f / PI;
}

// Incline in percent (rise / run x 100).
inline float percent() {
  if (!present) return 0;
  float d = (rawDeg() - zeroDeg) * (flip ? -1 : 1);
  return tanf(d * PI / 180.0f) * 100.0f;
}

}  // namespace incline
