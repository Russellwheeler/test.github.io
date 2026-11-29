// Turns a recorded run (one Sample per second) into a Garmin FIT activity file.
// Plain C++ with no Arduino dependencies, so it can be unit-tested on a PC (see test/).
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <math.h>

namespace fit {

constexpr uint32_t FIT_EPOCH = 631065600;   // 1989-12-31T00:00:00Z in Unix time
constexpr uint32_t RAW_MAGIC = 0x314E5552;  // "RUN1"

// Raw run file = RawHeader followed by Samples. Fixed 16-byte records, so a file cut off by
// a power cut is simply truncated to whole samples.
struct RawHeader {
  uint32_t magic;
  uint32_t startUnix;   // 0 if the clock wasn't set when the run started
  uint32_t reserved[2];
};
struct Sample {
  uint32_t t;           // seconds since run start (gaps = paused)
  uint32_t distCm;      // total distance so far
  uint16_t speedMmS;    // belt speed
  int16_t  grade;       // incline in 0.01 %
  uint8_t  hr;          // bpm, 0 = no reading
  uint8_t  flags;
  uint16_t reserved;
};
static_assert(sizeof(RawHeader) == 16, "RawHeader layout");
static_assert(sizeof(Sample) == 16, "Sample layout");

// Running totals, shared by the live display and the file builder.
struct Stats {
  uint32_t samples = 0, distCm = 0, lastT = 0, hrSum = 0, hrN = 0;
  uint16_t maxSpeed = 0;
  uint8_t maxHr = 0;
  float ascentM = 0, altM = 0, kcal = 0;

  void add(const Sample& s, float weightKg) {
    float dM = samples ? (float)((int64_t)s.distCm - (int64_t)distCm) / 100.0f : s.distCm / 100.0f;
    if (dM < 0) dM = 0;
    float g = s.grade / 10000.0f;          // fraction
    altM += dM * g;
    if (g > 0) ascentM += dM * g;
    // ACSM metabolic equations: walking below ~7.5 km/h, running above. 1 s per sample.
    float v = s.speedMmS / 1000.0f, mpm = v * 60, gp = g > 0 ? g : 0;
    if (v > 0.2f) {
      float vo2 = v < 2.083f ? 0.1f * mpm + 1.8f * mpm * gp + 3.5f : 0.2f * mpm + 0.9f * mpm * gp + 3.5f;
      kcal += vo2 * weightKg / 1000.0f * 5.0f / 60.0f;
    }
    if (s.speedMmS > maxSpeed) maxSpeed = s.speedMmS;
    if (s.hr) { hrSum += s.hr; hrN++; if (s.hr > maxHr) maxHr = s.hr; }
    distCm = s.distCm > distCm ? s.distCm : distCm;
    lastT = s.t;
    samples++;
  }
  uint8_t avgHr() const { return hrN ? (uint8_t)(hrSum / hrN) : 0xFF; }
  uint16_t avgSpeed() const { return samples ? (uint16_t)((uint64_t)distCm * 10 / samples) : 0; }
};

class In  { public: virtual size_t read(void* p, size_t n) = 0; virtual ~In() {} };
class Out { public:
  virtual bool write(const void* p, size_t n) = 0;
  virtual bool seek(uint32_t pos) = 0;
  virtual size_t read(void* p, size_t n) = 0;
  virtual ~Out() {}
};

inline uint16_t crc16(uint16_t crc, uint8_t b) {
  static const uint16_t T[16] = {0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
                                 0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400};
  uint16_t tmp = T[crc & 0xF];
  crc = (crc >> 4) & 0x0FFF; crc = crc ^ tmp ^ T[b & 0xF];
  tmp = T[crc & 0xF];
  crc = (crc >> 4) & 0x0FFF; crc = crc ^ tmp ^ T[(b >> 4) & 0xF];
  return crc;
}

// FIT base types
enum : uint8_t { ENUM = 0x00, U8 = 0x02, S16 = 0x83, U16 = 0x84, U32 = 0x86, U32Z = 0x8C };

class Builder {
 public:
  explicit Builder(Out& o) : o_(o) {}

  // Reads samples from `in` (positioned just after the RawHeader) and writes a complete FIT file.
  // Returns false if there were no samples or a write failed.
  bool build(In& in, uint32_t startUnix, float weightKg, int32_t tzOffsetS, uint32_t serial, Stats& st) {
    ok_ = true; size_ = 0;
    uint8_t hdr[14] = {0};
    if (!o_.write(hdr, sizeof hdr)) return false;      // placeholder, patched at the end
    const uint32_t t0 = startUnix - FIT_EPOCH;

    static const uint8_t F_FILE_ID[] = {0, 1, ENUM, 1, 2, U16, 2, 2, U16, 3, 4, U32Z, 4, 4, U32};
    def(0, 0, F_FILE_ID, sizeof F_FILE_ID / 3);
    begin(0); u8(4); u16(255); u16(1); u32(serial); u32(t0); end();   // activity, "development"

    static const uint8_t F_EVENT[] = {253, 4, U32, 0, 1, ENUM, 1, 1, ENUM};
    def(1, 21, F_EVENT, sizeof F_EVENT / 3);
    static const uint8_t F_RECORD[] = {253, 4, U32, 5, 4, U32, 6, 2, U16, 9, 2, S16, 78, 4, U32, 3, 1, U8};
    def(2, 20, F_RECORD, sizeof F_RECORD / 3);

    Sample s; bool first = true; uint32_t prevT = 0, firstT = 0;
    while (in.read(&s, sizeof s) == sizeof s) {
      if (!first && s.t <= prevT) continue;           // ignore anything out of order
      if (first) { firstT = s.t; event(t0 + s.t, 0); } // timer start
      else if (s.t - prevT > 2) { event(t0 + prevT, 4); event(t0 + s.t, 0); }  // pause, resume
      st.add(s, weightKg);
      begin(2);
      u32(t0 + s.t); u32(s.distCm); u16(s.speedMmS); u16((uint16_t)s.grade);
      float alt = (st.altM + 500.0f) * 5.0f;
      u32(alt < 0 ? 0 : (uint32_t)lroundf(alt));
      u8(s.hr ? s.hr : 0xFF);
      end();
      prevT = s.t; first = false;
    }
    if (first) return false;                          // nothing recorded

    const uint32_t tEnd = t0 + prevT, startT = t0 + firstT;
    const uint32_t elapsedMs = (prevT - firstT + 1) * 1000, timerMs = st.samples * 1000;
    const uint16_t kcal = (uint16_t)lroundf(st.kcal), ascent = (uint16_t)lroundf(st.ascentM);
    event(tEnd, 4);                                   // timer stop_all

    static const uint8_t F_LAP[] = {254, 2, U16, 253, 4, U32, 0, 1, ENUM, 1, 1, ENUM, 2, 4, U32,
      7, 4, U32, 8, 4, U32, 9, 4, U32, 11, 2, U16, 13, 2, U16, 14, 2, U16, 15, 1, U8, 16, 1, U8,
      21, 2, U16, 25, 1, ENUM, 39, 1, ENUM};
    def(3, 19, F_LAP, sizeof F_LAP / 3);
    begin(3); u16(0); u32(tEnd); u8(9); u8(1); u32(startT); u32(elapsedMs); u32(timerMs); u32(st.distCm);
    u16(kcal); u16(st.avgSpeed()); u16(st.maxSpeed); u8(st.avgHr()); u8(st.maxHr ? st.maxHr : 0xFF);
    u16(ascent); u8(1); u8(1); end();                 // sport running, sub_sport treadmill

    static const uint8_t F_SESSION[] = {254, 2, U16, 253, 4, U32, 0, 1, ENUM, 1, 1, ENUM, 2, 4, U32,
      5, 1, ENUM, 6, 1, ENUM, 7, 4, U32, 8, 4, U32, 9, 4, U32, 11, 2, U16, 14, 2, U16, 15, 2, U16,
      16, 1, U8, 17, 1, U8, 22, 2, U16, 25, 2, U16, 26, 2, U16};
    def(4, 18, F_SESSION, sizeof F_SESSION / 3);
    begin(4); u16(0); u32(tEnd); u8(8); u8(1); u32(startT); u8(1); u8(1); u32(elapsedMs); u32(timerMs);
    u32(st.distCm); u16(kcal); u16(st.avgSpeed()); u16(st.maxSpeed); u8(st.avgHr());
    u8(st.maxHr ? st.maxHr : 0xFF); u16(ascent); u16(0); u16(1); end();

    static const uint8_t F_ACTIVITY[] = {253, 4, U32, 0, 4, U32, 1, 2, U16, 2, 1, ENUM, 3, 1, ENUM,
      4, 1, ENUM, 5, 4, U32};
    def(5, 34, F_ACTIVITY, sizeof F_ACTIVITY / 3);
    begin(5); u32(tEnd); u32(timerMs); u16(1); u8(0); u8(26); u8(1); u32(tEnd + tzOffsetS); end();

    if (!ok_) return false;
    // Patch the header with the real data size, then append the whole-file CRC.
    hdr[0] = 14; hdr[1] = 0x10; hdr[2] = 2132 & 0xFF; hdr[3] = 2132 >> 8;
    hdr[4] = size_; hdr[5] = size_ >> 8; hdr[6] = size_ >> 16; hdr[7] = size_ >> 24;
    hdr[8] = '.'; hdr[9] = 'F'; hdr[10] = 'I'; hdr[11] = 'T';
    uint16_t hc = 0; for (int i = 0; i < 12; i++) hc = crc16(hc, hdr[i]);
    hdr[12] = hc; hdr[13] = hc >> 8;
    if (!o_.seek(0) || !o_.write(hdr, sizeof hdr) || !o_.seek(0)) return false;
    uint16_t crc = 0; uint8_t buf[256]; uint32_t left = 14 + size_;
    while (left) {
      size_t n = o_.read(buf, left < sizeof buf ? left : sizeof buf);
      if (!n) return false;
      for (size_t i = 0; i < n; i++) crc = crc16(crc, buf[i]);
      left -= n;
    }
    uint8_t c[2] = {(uint8_t)crc, (uint8_t)(crc >> 8)};
    return o_.seek(14 + size_) && o_.write(c, 2);
  }

 private:
  Out& o_;
  uint32_t size_ = 0;
  bool ok_ = true;
  uint8_t b_[96];
  size_t n_ = 0;

  void begin(uint8_t local) { n_ = 0; u8(local & 0x0F); }
  void end() { if (!o_.write(b_, n_)) ok_ = false; size_ += n_; n_ = 0; }
  void u8(uint8_t v) { if (n_ < sizeof b_) b_[n_++] = v; }
  void u16(uint16_t v) { u8(v); u8(v >> 8); }
  void u32(uint32_t v) { u16(v); u16(v >> 16); }
  void def(uint8_t local, uint16_t global, const uint8_t* f, size_t count) {
    n_ = 0; u8(0x40 | (local & 0x0F)); u8(0); u8(0); u16(global); u8(count);   // little-endian
    for (size_t i = 0; i < count * 3; i++) u8(f[i]);
    end();
  }
  void event(uint32_t ts, uint8_t type) { begin(1); u32(ts); u8(0); u8(type); end(); }  // timer event
};

}  // namespace fit
