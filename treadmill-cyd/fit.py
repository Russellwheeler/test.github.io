# Turns a recorded run into a Garmin FIT activity file (sport running, sub-sport treadmill).
# Runs on MicroPython and on desktop Python (see tools/test_fit.py).
import struct

FIT_EPOCH = 631065600            # 1989-12-31T00:00:00Z as a Unix timestamp
RAW_MAGIC = 0x314E5552           # "RUN1"

# Raw run file: a 16-byte header, then one 16-byte sample per second while the belt moves.
HEADER = "<IIII"                 # magic, start time (Unix, 0 = clock unknown), reserved x2
SAMPLE = "<IIHhBBH"              # t (s since start), distance (cm), speed (mm/s), grade (0.01 %), hr, flags, pad
HEADER_SIZE = 16
SAMPLE_SIZE = 16


def pack_header(start_unix):
    return struct.pack(HEADER, RAW_MAGIC, start_unix, 0, 0)


def pack_sample(t, dist_cm, speed_mms, grade_x100, hr):
    return struct.pack(SAMPLE, t, dist_cm, speed_mms, grade_x100, hr, 0, 0)


class Stats:
    """Running totals, shared by the live display and the file builder."""

    def __init__(self):
        self.samples = 0
        self.dist_cm = 0
        self.last_t = 0
        self.hr_sum = 0
        self.hr_n = 0
        self.max_speed = 0
        self.max_hr = 0
        self.ascent_m = 0.0
        self.alt_m = 0.0
        self.kcal = 0.0

    def add(self, t, dist_cm, speed_mms, grade_x100, hr, weight_kg):
        d_m = (dist_cm - self.dist_cm) / 100 if self.samples else dist_cm / 100
        if d_m < 0:
            d_m = 0
        g = grade_x100 / 10000
        self.alt_m += d_m * g
        if g > 0:
            self.ascent_m += d_m * g
        # ACSM metabolic equations: walking below ~7.5 km/h, running above. One sample = 1 s.
        v = speed_mms / 1000
        if v > 0.2:
            mpm = v * 60
            gp = g if g > 0 else 0
            if v < 2.083:
                vo2 = 0.1 * mpm + 1.8 * mpm * gp + 3.5
            else:
                vo2 = 0.2 * mpm + 0.9 * mpm * gp + 3.5
            self.kcal += vo2 * weight_kg / 1000 * 5 / 60
        if speed_mms > self.max_speed:
            self.max_speed = speed_mms
        if hr:
            self.hr_sum += hr
            self.hr_n += 1
            if hr > self.max_hr:
                self.max_hr = hr
        if dist_cm > self.dist_cm:
            self.dist_cm = dist_cm
        self.last_t = t
        self.samples += 1

    def avg_hr(self):
        return self.hr_sum // self.hr_n if self.hr_n else 0xFF

    def avg_speed(self):
        return self.dist_cm * 10 // self.samples if self.samples else 0


def _crc16(crc, data):
    T = (0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
         0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400)
    for b in data:
        tmp = T[crc & 0xF]
        crc = ((crc >> 4) & 0x0FFF) ^ tmp ^ T[b & 0xF]
        tmp = T[crc & 0xF]
        crc = ((crc >> 4) & 0x0FFF) ^ tmp ^ T[(b >> 4) & 0xF]
    return crc


# FIT base types
ENUM, U8, S16, U16, U32, U32Z = 0x00, 0x02, 0x83, 0x84, 0x86, 0x8C
_FMT = {ENUM: "B", U8: "B", S16: "h", U16: "H", U32: "I", U32Z: "I"}

# (local message number, global message number, fields as (field number, base type))
FILE_ID = (0, 0, ((0, ENUM), (1, U16), (2, U16), (3, U32Z), (4, U32)))
EVENT = (1, 21, ((253, U32), (0, ENUM), (1, ENUM)))
RECORD = (2, 20, ((253, U32), (5, U32), (6, U16), (9, S16), (78, U32), (3, U8)))
LAP = (3, 19, ((254, U16), (253, U32), (0, ENUM), (1, ENUM), (2, U32), (7, U32), (8, U32), (9, U32),
               (11, U16), (13, U16), (14, U16), (15, U8), (16, U8), (21, U16), (25, ENUM), (39, ENUM)))
SESSION = (4, 18, ((254, U16), (253, U32), (0, ENUM), (1, ENUM), (2, U32), (5, ENUM), (6, ENUM), (7, U32),
                   (8, U32), (9, U32), (11, U16), (14, U16), (15, U16), (16, U8), (17, U8), (22, U16),
                   (25, U16), (26, U16)))
ACTIVITY = (5, 34, ((253, U32), (0, U32), (1, U16), (2, ENUM), (3, ENUM), (4, ENUM), (5, U32)))


class _Writer:
    def __init__(self, f):
        self.f = f
        self.size = 0
        self.fmts = {}

    def define(self, msg):
        local, glob, fields = msg
        out = struct.pack("<BBBHB", 0x40 | local, 0, 0, glob, len(fields))
        for num, typ in fields:
            out += struct.pack("BBB", num, struct.calcsize(_FMT[typ]), typ)
        self.fmts[local] = "<B" + "".join(_FMT[t] for _, t in fields)
        self._out(out)

    def data(self, msg, *values):
        local = msg[0]
        self._out(struct.pack(self.fmts[local], local, *values))

    def _out(self, b):
        self.f.write(b)
        self.size += len(b)


def build(raw, out, start_unix, weight_kg, tz_offset_s=0, serial=1):
    """Read samples from file `raw` (positioned after the header) and write a FIT file to `out`,
    which must be opened for reading and writing ("w+b"). Returns Stats, or None if empty."""
    out.write(bytes(14))                         # header placeholder
    w = _Writer(out)
    t0 = start_unix - FIT_EPOCH
    st = Stats()

    w.define(FILE_ID)
    w.data(FILE_ID, 4, 255, 1, serial & 0xFFFFFFFF, t0)      # activity file, "development" manufacturer
    w.define(EVENT)
    w.define(RECORD)

    first_t = prev_t = None
    while True:
        b = raw.read(SAMPLE_SIZE)
        if not b or len(b) < SAMPLE_SIZE:
            break
        t, dist, spd, grade, hr, _, _ = struct.unpack(SAMPLE, b)
        if prev_t is not None and t <= prev_t:
            continue                             # ignore anything out of order
        if first_t is None:
            first_t = t
            w.data(EVENT, t0 + t, 0, 0)          # timer start
        elif t - prev_t > 2:                     # a pause: timer stop, then start
            w.data(EVENT, t0 + prev_t, 0, 4)
            w.data(EVENT, t0 + t, 0, 0)
        st.add(t, dist, spd, grade, hr, weight_kg)
        alt = int((st.alt_m + 500) * 5 + 0.5)
        w.data(RECORD, t0 + t, dist, spd, grade, max(0, alt), hr if hr else 0xFF)
        prev_t = t
    if first_t is None:
        return None

    t_end = t0 + prev_t
    start = t0 + first_t
    elapsed_ms = (prev_t - first_t + 1) * 1000
    timer_ms = st.samples * 1000
    kcal = int(st.kcal + 0.5)
    ascent = int(st.ascent_m + 0.5)
    max_hr = st.max_hr or 0xFF
    w.data(EVENT, t_end, 0, 4)                   # timer stop

    w.define(LAP)
    w.data(LAP, 0, t_end, 9, 1, start, elapsed_ms, timer_ms, st.dist_cm, kcal, st.avg_speed(),
           st.max_speed, st.avg_hr(), max_hr, ascent, 1, 1)
    w.define(SESSION)
    w.data(SESSION, 0, t_end, 8, 1, start, 1, 1, elapsed_ms, timer_ms, st.dist_cm, kcal, st.avg_speed(),
           st.max_speed, st.avg_hr(), max_hr, ascent, 0, 1)
    w.define(ACTIVITY)
    w.data(ACTIVITY, t_end, timer_ms, 1, 0, 26, 1, t_end + tz_offset_s)

    # Patch the header with the data size, then append a CRC over the whole file.
    hdr = struct.pack("<BBHI4s", 14, 0x10, 2132, w.size, b".FIT")
    hdr += struct.pack("<H", _crc16(0, hdr))
    out.seek(0)
    out.write(hdr)
    out.seek(0)
    crc, left = 0, 14 + w.size
    while left:
        chunk = out.read(min(512, left))
        if not chunk:
            raise OSError("short read while computing FIT CRC")
        crc = _crc16(crc, chunk)
        left -= len(chunk)
    out.seek(14 + w.size)
    out.write(struct.pack("<H", crc))
    return st
