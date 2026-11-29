"""Desktop test of fit.py: builds a FIT file from a simulated run and decodes it with fitdecode.
   pip install fitdecode ; python3 tools/test_fit.py
"""
import io, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fit
import fitdecode

raw = io.BytesIO()
dist = 0
for t in range(1500):
    if 600 <= t < 660:
        continue                                   # 60 s pause
    kmh = 6 if t < 300 else 10
    grade = 100 if t < 900 else 500                # 1 % then 5 %
    dist += int(kmh / 3.6 * 100)
    raw.write(fit.pack_sample(t, dist, int(kmh / 3.6 * 1000), grade, 0 if t < 60 else 140))
raw.seek(0)

path = os.path.join(tempfile.mkdtemp(), "test.fit")
with open(path, "w+b") as out:
    st = fit.build(raw, out, 1764417600, 75, 3600, 42)
print("built: %d samples, %.1f m, %.1f m climb, %d kcal" % (st.samples, st.dist_cm / 100, st.ascent_m, st.kcal))

msgs = {}
with fitdecode.FitReader(path, check_crc=fitdecode.CrcCheck.RAISE) as fr:
    for m in fr:
        if isinstance(m, fitdecode.FitDataMessage):
            msgs.setdefault(m.name, []).append({f.name: f.value for f in m.fields})
s = msgs["session"][0]
print({k: len(v) for k, v in msgs.items()})
print("session:", {k: s[k] for k in ("sport", "sub_sport", "start_time", "total_distance", "total_timer_time",
                                     "total_elapsed_time", "avg_heart_rate", "total_ascent", "total_calories")})
print("events:", [(e["timestamp"].strftime("%H:%M:%S"), e["event_type"]) for e in msgs["event"]])
print("last record:", msgs["record"][-1])
assert s["sport"] == "running" and s["sub_sport"] == "treadmill"
assert len(msgs["record"]) == 1440 and abs(s["total_distance"] - st.dist_cm / 100) < 0.01
print("OK - CRC valid and fields decode")
