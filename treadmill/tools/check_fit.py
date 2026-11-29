import sys, fitdecode
msgs = {}
with fitdecode.FitReader(sys.argv[1], check_crc=fitdecode.CrcCheck.RAISE) as fr:
    for m in fr:
        if isinstance(m, fitdecode.FitDataMessage):
            msgs.setdefault(m.name, []).append({f.name: f.value for f in m.fields})
s = msgs["session"][0]
print({k: len(v) for k, v in msgs.items()})
print({k: s[k] for k in ("sport", "sub_sport", "start_time", "total_distance", "total_timer_time", "total_elapsed_time",
                         "avg_speed", "avg_heart_rate", "total_ascent", "total_calories")})
print("events:", [e["event_type"] for e in msgs["event"]], "| last record:", msgs["record"][-1])
