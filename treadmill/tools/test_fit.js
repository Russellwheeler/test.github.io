// node tools/test_fit.js out.fit   then   python3 tools/check_fit.py out.fit
const { build } = require('../fit.js');
const fs = require('fs');
const start = Date.UTC(2026, 10, 29, 12, 0, 0), samples = [];
let d = 0;
for (let t = 0; t < 1500; t++) {
  if (t >= 600 && t < 660) continue;                       // 60 s pause
  const kmh = t < 300 ? 6 : 10, v = kmh / 3.6;
  d += v;
  samples.push({ at: start + t * 1000, d, v, g: t < 900 ? 1 : 5, hr: t < 60 ? null : 140 });
}
const r = build(samples, { weightKg: 75, tzOffsetS: 0, serial: 42 });
fs.writeFileSync(process.argv[2], r.bytes);
console.log('built', r.bytes.length, 'bytes', r.distM.toFixed(1), 'm', r.timerS, 's', r.ascentM.toFixed(1), 'm climb', Math.round(r.kcal), 'kcal');
