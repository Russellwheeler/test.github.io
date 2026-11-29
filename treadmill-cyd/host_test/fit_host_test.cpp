// Host-side test of the FIT encoder (no ESP32 needed):
//   g++ -std=c++17 -I../src fit_host_test.cpp -o fit_test && ./fit_test out.fit && python3 check_fit.py out.fit
#include <cstdio>
#include "fit_builder.h"

struct VecIn : fit::In {
  fit::Sample* s; size_t n, i = 0;
  VecIn(fit::Sample* s, size_t n) : s(s), n(n) {}
  size_t read(void* p, size_t len) override {
    if (i >= n || len != sizeof(fit::Sample)) return 0;
    *(fit::Sample*)p = s[i++]; return len;
  }
};
struct FileOut : fit::Out {
  FILE* f; FileOut(FILE* f) : f(f) {}
  bool write(const void* p, size_t n) override { return fwrite(p, 1, n, f) == n; }
  bool seek(uint32_t pos) override { return fseek(f, pos, SEEK_SET) == 0; }
  size_t read(void* p, size_t n) override { return fread(p, 1, n, f); }
};

int main(int argc, char** argv) {
  if (argc < 2) { fprintf(stderr, "usage: fit_test out.fit\n"); return 2; }
  static fit::Sample s[2000]; size_t n = 0; uint32_t dist = 0;
  for (uint32_t t = 0; t < 1500; t++) {
    if (t >= 600 && t < 660) continue;                  // 60 s pause
    float kmh = t < 300 ? 6 : 10;                       // walk then run
    int16_t grade = t < 900 ? 100 : 500;                // 1 % then 5 %
    dist += (uint32_t)(kmh / 3.6f * 100);
    s[n++] = {t, dist, (uint16_t)(kmh / 3.6f * 1000), grade, (uint8_t)(t < 60 ? 0 : 140), 0, 0};
  }
  FILE* f = fopen(argv[1], "w+b");
  FileOut out(f); VecIn in(s, n); fit::Stats st;
  bool ok = fit::Builder(out).build(in, 1764417600 /* 2025-11-29 12:00Z */, 75, 0, 42, st);
  fclose(f);
  printf("ok=%d samples=%u dist=%.1fm ascent=%.1fm kcal=%.0f avgHr=%u\n", ok, st.samples, st.distCm / 100.0, st.ascentM, st.kcal, st.avgHr());
  return ok ? 0 : 1;
}
