import sys, fitdecode, collections
msgs = collections.defaultdict(list)
with fitdecode.FitReader(sys.argv[1], check_crc=fitdecode.CrcCheck.RAISE) as fr:
    for fr_ in fr:
        if isinstance(fr_, fitdecode.FitDataMessage):
            msgs[fr_.name].append({f.name: f.value for f in fr_.fields})
print({k: len(v) for k, v in msgs.items()})
r = msgs['record']; print('first record', r[0]); print('last record', r[-1])
print('events', [(e['timestamp'].time(), e['event_type']) for e in msgs['event']])
print('session', {k: msgs['session'][0][k] for k in ('sport','sub_sport','total_distance','total_timer_time','total_elapsed_time','avg_speed','avg_heart_rate','total_ascent','total_calories','start_time')})
print('activity', msgs['activity'][0])
