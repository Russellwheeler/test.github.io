// Builds a Garmin FIT activity file (sport running, sub-sport treadmill) from per-second samples.
// samples: [{at: epoch ms, d: metres, v: m/s, g: incline %, hr: bpm or null}], one per second while moving.
// Returns a Uint8Array. Works in the browser and in Node (for tests).
(function (root) {
  'use strict';
  const FIT_EPOCH = 631065600;                    // 1989-12-31T00:00:00Z in Unix seconds
  const ENUM = 0x00, U8 = 0x02, S16 = 0x83, U16 = 0x84, U32 = 0x86, U32Z = 0x8C;
  const SIZE = { [ENUM]: 1, [U8]: 1, [S16]: 2, [U16]: 2, [U32]: 4, [U32Z]: 4 };
  const CRC = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
               0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400];
  function crc16(crc, bytes) {
    for (const b of bytes) {
      let t = CRC[crc & 0xF]; crc = ((crc >> 4) & 0x0FFF) ^ t ^ CRC[b & 0xF];
      t = CRC[crc & 0xF]; crc = ((crc >> 4) & 0x0FFF) ^ t ^ CRC[(b >> 4) & 0xF];
    }
    return crc;
  }
  // [local message, global message, [[field number, base type], ...]]
  const FILE_ID = [0, 0, [[0, ENUM], [1, U16], [2, U16], [3, U32Z], [4, U32]]];
  const EVENT = [1, 21, [[253, U32], [0, ENUM], [1, ENUM]]];
  const RECORD = [2, 20, [[253, U32], [5, U32], [6, U16], [9, S16], [78, U32], [3, U8]]];
  const LAP = [3, 19, [[254, U16], [253, U32], [0, ENUM], [1, ENUM], [2, U32], [7, U32], [8, U32], [9, U32],
    [11, U16], [13, U16], [14, U16], [15, U8], [16, U8], [21, U16], [25, ENUM], [39, ENUM]]];
  const SESSION = [4, 18, [[254, U16], [253, U32], [0, ENUM], [1, ENUM], [2, U32], [5, ENUM], [6, ENUM],
    [7, U32], [8, U32], [9, U32], [11, U16], [14, U16], [15, U16], [16, U8], [17, U8], [22, U16],
    [25, U16], [26, U16]]];
  const ACTIVITY = [5, 34, [[253, U32], [0, U32], [1, U16], [2, ENUM], [3, ENUM], [4, ENUM], [5, U32]]];

  function build(samples, opts = {}) {
    if (!samples.length) throw new Error('nothing recorded');
    const weight = opts.weightKg || 75, tzOffset = opts.tzOffsetS || 0;
    const out = []; let size = 0;
    const push = bytes => { out.push(bytes); size += bytes.length; };
    function def([local, glob, fields]) {
      const b = new Uint8Array(6 + fields.length * 3), v = new DataView(b.buffer);
      b[0] = 0x40 | local; v.setUint16(3, glob, true); b[5] = fields.length;
      fields.forEach(([n, t], i) => { b[6 + i * 3] = n; b[7 + i * 3] = SIZE[t]; b[8 + i * 3] = t; });
      push(b);
    }
    function data([local, , fields], ...vals) {
      const b = new Uint8Array(1 + fields.reduce((a, [, t]) => a + SIZE[t], 0)), v = new DataView(b.buffer);
      b[0] = local; let o = 1;
      fields.forEach(([, t], i) => {
        const x = Math.round(vals[i]);
        if (SIZE[t] === 1) v.setUint8(o, x & 0xFF);
        else if (t === S16) v.setInt16(o, x, true);
        else if (SIZE[t] === 2) v.setUint16(o, x & 0xFFFF, true);
        else v.setUint32(o, x >>> 0, true);
        o += SIZE[t];
      });
      push(b);
    }
    const ts = ms => Math.floor(ms / 1000) - FIT_EPOCH;

    // totals
    let dist = 0, alt = 0, ascent = 0, kcal = 0, maxV = 0, hrSum = 0, hrN = 0, maxHr = 0, prevD = 0;
    const t0 = ts(samples[0].at), tEnd = ts(samples[samples.length - 1].at);

    def(FILE_ID); data(FILE_ID, 4, 255, 1, opts.serial || 1, t0);
    def(EVENT); def(RECORD);
    data(EVENT, t0, 0, 0);                                     // timer start
    let prevT = null;
    for (const s of samples) {
      const t = ts(s.at);
      if (prevT !== null && t <= prevT) continue;
      if (prevT !== null && t - prevT > 2) { data(EVENT, prevT, 0, 4); data(EVENT, t, 0, 0); }  // pause
      const dM = Math.max(0, s.d - prevD), g = (s.g || 0) / 100;
      prevD = Math.max(prevD, s.d); dist = prevD;
      alt += dM * g; if (g > 0) ascent += dM * g;
      const mpm = s.v * 60, gp = Math.max(0, g);
      if (s.v > 0.2) {                                         // ACSM walking / running VO2, 1 s per sample
        const vo2 = (s.v < 2.083 ? 0.1 * mpm + 1.8 * mpm * gp : 0.2 * mpm + 0.9 * mpm * gp) + 3.5;
        kcal += vo2 * weight / 1000 * 5 / 60;
      }
      maxV = Math.max(maxV, s.v);
      if (s.hr) { hrSum += s.hr; hrN++; maxHr = Math.max(maxHr, s.hr); }
      data(RECORD, t, dist * 100, s.v * 1000, (s.g || 0) * 100, Math.max(0, (alt + 500) * 5), s.hr || 0xFF);
      prevT = t;
    }
    const n = samples.length, timerMs = n * 1000, elapsedMs = (tEnd - t0 + 1) * 1000;
    const avgV = n ? dist / n : 0, avgHr = hrN ? Math.floor(hrSum / hrN) : 0xFF;
    data(EVENT, tEnd, 0, 4);                                   // timer stop
    def(LAP); data(LAP, 0, tEnd, 9, 1, t0, elapsedMs, timerMs, dist * 100, kcal, avgV * 1000, maxV * 1000,
      avgHr, maxHr || 0xFF, ascent, 1, 1);
    def(SESSION); data(SESSION, 0, tEnd, 8, 1, t0, 1, 1, elapsedMs, timerMs, dist * 100, kcal, avgV * 1000,
      maxV * 1000, avgHr, maxHr || 0xFF, ascent, 0, 1);
    def(ACTIVITY); data(ACTIVITY, tEnd, timerMs, 1, 0, 26, 1, tEnd + tzOffset);

    const file = new Uint8Array(14 + size + 2), hv = new DataView(file.buffer);
    file[0] = 14; file[1] = 0x10; hv.setUint16(2, 2132, true); hv.setUint32(4, size, true);
    file.set([0x2E, 0x46, 0x49, 0x54], 8);                     // ".FIT"
    hv.setUint16(12, crc16(0, file.subarray(0, 12)), true);
    let o = 14; for (const b of out) { file.set(b, o); o += b.length; }
    hv.setUint16(o, crc16(0, file.subarray(0, o)), true);
    return { bytes: file, distM: dist, timerS: n, kcal, ascentM: ascent, avgHr: hrN ? avgHr : null };
  }

  const api = { build };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.FitFile = api;
})(this);
