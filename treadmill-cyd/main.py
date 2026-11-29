# Treadmill recorder for the ESP32 "Cheap Yellow Display" (ESP32-2432S028R), MicroPython.
#  - belt speed + incline from sensors, or from an emulated treadmill (config.SIMULATE)
#  - heart rate from a Bluetooth strap
#  - starts recording when the belt moves, pauses when it stops, finishes after AUTO_FINISH_MIN
#  - builds a FIT file and uploads it to intervals.icu (retries later if offline)
import gc
import json
import os
import struct
import time
import machine
import config
import fit
import net
from display import Display, rgb, W
from touch import Touch
from sensors import RealTreadmill, SimTreadmill
from hr import HeartRate

BG = rgb(15, 17, 21)
PANEL = rgb(28, 31, 40)
BTN = rgb(44, 49, 60)
TEXT = rgb(238, 241, 246)
MUTED = rgb(142, 151, 168)
ACCENT = rgb(46, 230, 166)
REC = rgb(255, 90, 95)
WARN = rgb(245, 197, 66)
SPD = rgb(31, 139, 255)
INC = rgb(180, 107, 255)
DARK = rgb(6, 43, 31)

IDLE, RUNNING, PAUSED = 0, 1, 2
MAIN, SETUP = 0, 1
RAW = "run.raw"
RUNS = "runs"
OUT = "out.fit"


def fmt_time(s):
    s = int(s)
    if s >= 3600:
        return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60)
    return "%d:%02d" % (s // 60, s % 60)


def exists(p):
    try:
        os.stat(p)
        return True
    except OSError:
        return False


class Btn:
    def __init__(self, x, y, w, h):
        self.x, self.y, self.w, self.h = x, y, w, h

    def hit(self, p):
        return p and self.x <= p[0] < self.x + self.w and self.y <= p[1] < self.y + self.h

    def draw(self, d, label, bg=BTN, fg=TEXT):
        d.fill_rect(self.x, self.y, self.w, self.h, bg)
        scale = 2 if len(label) * 16 <= self.w - 6 else 1
        tw = len(label) * 8 * scale
        d.text(label, self.x + (self.w - tw) // 2, self.y + (self.h - 8 * scale) // 2, fg, bg, scale)


# main screen
B_SETUP, B_FINISH = Btn(4, 190, 92, 46), Btn(102, 190, 214, 46)
B_S_DN, B_S_UP, B_AUTO = Btn(4, 102, 56, 32), Btn(64, 102, 56, 32), Btn(124, 102, 72, 32)
B_I_DN, B_I_UP = Btn(200, 102, 56, 32), Btn(260, 102, 56, 32)
# setup screen
B_DONE = Btn(236, 4, 80, 32)
B_CAL_DN, B_CAL_UP, B_CAL = Btn(84, 44, 36, 32), Btn(200, 44, 36, 32), Btn(240, 44, 76, 32)
B_ZERO, B_FLIP = Btn(140, 100, 96, 32), Btn(240, 100, 76, 32)
B_FORGET = Btn(224, 140, 92, 32)
B_UNITS, B_UPLOAD, B_TOUCH = Btn(4, 196, 100, 40), Btn(108, 196, 120, 40), Btn(232, 196, 84, 40)


class App:
    def __init__(self):
        self.d = Display()
        self.t = Touch()
        self.s = self.load()
        self.mph = self.s.get("mph", config.DEFAULT_MPH)
        self.screen = MAIN
        self.cache = {}
        self.msg, self.msg_color, self.msg_until = "", TEXT, 0
        self.detail = ""
        self.hr = None

        self.d.fill(BG)
        self.d.text("Treadmill", 88, 80, TEXT, BG, 3)
        self.d.text("touch now to recalibrate", 64, 140, MUTED, BG, 1)
        touched = False
        for _ in range(30):
            if self.t.raw():
                touched = True
                break
            time.sleep_ms(50)
        if touched or not self.t.cal:
            self.calibrate_touch()

        self.tm = SimTreadmill(self.s) if config.SIMULATE else RealTreadmill(self.s)
        self.speed_ms = 0.0
        self.grade = 0.0
        self.sim_bpm = 70.0

        # recording
        self.state = IDLE
        self.stats = fit.Stats()
        self.raw = None
        self.run_start = 0          # ticks_ms when the belt started
        self.base_m = 0.0           # treadmill distance at run start
        self.start_unix = 0
        self.last_sample = 0
        self.move_since = None
        self.move_m = 0.0
        self.stop_since = None
        self.paused_at = 0
        self.fix_path = None        # saved run whose start time is unknown (clock wasn't set)
        self.fix_start = 0
        self.hold_start = None
        self.was_touched = False

        # speed calibration
        self.cal_kmh = 10.0
        self.cal_start = None
        self.cal_m = 0

        try:
            os.mkdir(RUNS)
        except OSError:
            pass
        self.recover()
        self.open_screen(MAIN)

        self.pending = len(self.pending_runs())
        if self.pending:
            self.upload_pending()
        else:
            self.show_now("Setting clock...", WARN)
            ok = net.wifi_on()
            net.wifi_off()
            if not ok:
                self.say("No WiFi", WARN)
                self.detail = "Runs are saved and uploaded later"
            elif not net.clock_set():
                self.say("Clock not set", WARN)
            else:
                self.say("Ready", TEXT, 3000)
        self.hr = HeartRate(self.s, self.save)

    # ---------------------------------------------------------------- settings
    def load(self):
        try:
            with open("settings.json") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save(self):
        with open("settings.json", "w") as f:
            json.dump(self.s, f)

    # ---------------------------------------------------------------- messages / helpers
    def say(self, m, color=TEXT, ms=15000):
        self.msg, self.msg_color = m, color
        self.msg_until = time.ticks_add(time.ticks_ms(), ms)

    def show_now(self, m, color=TEXT):
        """Status line drawn immediately (used while blocking on WiFi/upload)."""
        self.say(m, color)
        if self.screen != MAIN:
            self.open_screen(MAIN)
        self.field("status", 0, 0, W, 22, m, 2, color, PANEL, force=True)

    def units(self, kmh):
        return kmh / 1.609344 if self.mph else kmh

    def unit_name(self):
        return "MPH" if self.mph else "KM/H"

    def bpm(self):
        if self.hr and self.hr.fresh():
            return self.hr.bpm
        if config.SIM_HR and self.tm.simulated and self.speed_ms > 0.2:
            return int(self.sim_bpm)
        return 0

    def pending_runs(self):
        try:
            return [RUNS + "/" + n for n in sorted(os.listdir(RUNS))]
        except OSError:
            return []

    def next_run_path(self):
        n = self.s.get("run_no", 0) + 1
        self.s["run_no"] = n
        self.save()
        return "%s/run%05d.raw" % (RUNS, n)

    # ---------------------------------------------------------------- drawing
    def field(self, key, x, y, w, h, text, scale, fg, bg, align="l", force=False):
        """Redraws a text field only when its text changes."""
        if not force and self.cache.get(key) == text:
            return
        self.cache[key] = text
        self.d.fill_rect(x, y, w, h, bg)
        tw = len(text) * 8 * scale
        xx = x + 2 if align == "l" else (x + w - tw - 2 if align == "r" else x + (w - tw) // 2)
        self.d.text(text, max(x, xx), y + (h - 8 * scale) // 2, fg, bg, scale)

    def seg_field(self, key, x, y, w, h, text, dw, t, fg, align="l"):
        if self.cache.get(key) == text:
            return
        self.cache[key] = text
        self.d.fill_rect(x, y, w, h, BG)
        sw = self.d.seg_width(text, dw, t)
        xx = x if align == "l" else x + w - sw
        self.d.seg_text(text, xx, y, dw, h, t, fg, BG)

    def open_screen(self, s):
        self.screen = s
        self.cache = {}
        d = self.d
        d.fill(BG)
        if s == MAIN:
            d.fill_rect(0, 0, W, 22, PANEL)
            sim = " - EMULATED" if self.tm.simulated else ""
            d.text(self.unit_name() + sim, 6, 26, SPD if self.tm.simulated else MUTED, BG, 1)
            d.text("INCLINE %", 244, 26, INC, BG, 1)
            if self.tm.simulated:
                B_S_DN.draw(d, "-", SPD)
                B_S_UP.draw(d, "+", SPD)
                B_I_DN.draw(d, "-", INC)
                B_I_UP.draw(d, "+", INC)
            d.fill_rect(2, 138, 316, 46, PANEL)
            for label, x, w in (("TIME", 2, 116), ("MILES" if self.mph else "KM", 120, 80),
                                ("BPM", 202, 54), ("KCAL", 258, 60)):
                d.text(label, x + (w - len(label) * 8) // 2, 142, MUTED, PANEL, 1)
            B_SETUP.draw(d, "Setup")
        else:
            d.text("SETUP", 6, 10, TEXT, BG, 3)
            B_DONE.draw(d, "Done", ACCENT, DARK)
            d.text("Speed", 6, 52, TEXT, BG, 2)
            B_CAL_DN.draw(d, "-")
            B_CAL_UP.draw(d, "+")
            B_CAL.draw(d, "Cal")
            d.text("Incl", 6, 108, TEXT, BG, 2)
            B_ZERO.draw(d, "Zero")
            B_FLIP.draw(d, "Flip")
            d.text("HR", 6, 148, TEXT, BG, 2)
            B_FORGET.draw(d, "Reset")
            B_UNITS.draw(d, self.unit_name())
            B_UPLOAD.draw(d, "Upload")
            B_TOUCH.draw(d, "Touch")

    def render_main(self, now):
        if self.state == RUNNING:
            st, c = "Recording", REC
        elif self.state == PAUSED:
            left = config.AUTO_FINISH_MIN * 60 - time.ticks_diff(now, self.paused_at) // 1000
            st, c = "Paused - saves " + fmt_time(max(0, left)), WARN
        elif time.ticks_diff(self.msg_until, now) > 0:
            st, c = self.msg, self.msg_color
        elif self.pending:
            st, c = "%d run(s) to upload" % self.pending, WARN
        else:
            st, c = "Ready - start belt", TEXT
        self.field("status", 0, 0, W, 22, st, 2, c, PANEL)

        kmh = self.speed_ms * 3.6
        self.seg_field("spd", 4, 36, 196, 60, "%.1f" % self.units(kmh), 36, 7, TEXT)
        inc = "%.1f" % self.grade if self.tm.incline() is not None else "--"
        self.seg_field("inc", 204, 36, 112, 38, inc, 22, 5, INC, "r")
        pace = "--"
        if kmh > 1:
            pace = fmt_time(3600 / self.units(kmh))
            if len(pace) <= 4:
                pace += "/mi" if self.mph else "/km"
        self.field("pace", 204, 80, 114, 18, pace, 2, ACCENT, BG, "r")
        if self.tm.simulated:
            auto = "STOP" if self.tm.program_running() else "AUTO"
            if self.cache.get("auto") != auto:
                self.cache["auto"] = auto
                B_AUTO.draw(self.d, auto, REC if auto == "STOP" else ACCENT, DARK if auto == "AUTO" else TEXT)

        st = self.stats
        self.field("time", 2, 156, 116, 22, fmt_time(st.samples), 2, TEXT, PANEL, "c")
        self.field("dist", 120, 156, 80, 22, "%.2f" % (st.dist_cm / 100000 / (1.609344 if self.mph else 1)),
                   2, TEXT, PANEL, "c")
        b = self.bpm()
        self.field("bpm", 202, 156, 54, 22, str(b) if b else "--", 2, REC if b else MUTED, PANEL, "c")
        self.field("kcal", 258, 156, 60, 22, str(int(st.kcal)), 2, TEXT, PANEL, "c")

        if self.state != IDLE:
            label, bg, fg = "Hold: finish", REC, TEXT
        elif self.pending:
            label, bg, fg = "Upload now", ACCENT, DARK
        else:
            label, bg, fg = "Start belt", PANEL, MUTED
        if self.cache.get("finish") != label:
            self.cache["finish"] = label
            B_FINISH.draw(self.d, label, bg, fg)

    def render_setup(self, now):
        sim = self.tm.simulated
        self.field("calspd", 122, 44, 76, 32, "%.1f" % self.units(self.cal_kmh), 2, TEXT, BG, "c")
        if sim:
            info = "Emulated treadmill: nothing to calibrate"
        elif self.cal_start is not None:
            left = 20 - time.ticks_diff(now, self.cal_start) // 1000
            info = "Keep the belt at %.1f %s... %ds" % (self.units(self.cal_kmh), self.unit_name(), left)
        else:
            sp = self.tm.speed
            info = "%.4f m/pulse  %.1f p/s = %.1f %s" % (sp.mpp, sp.rate(), self.units(self.speed_ms * 3.6),
                                                       self.unit_name())
        self.field("calinfo", 4, 80, 312, 12, info, 1, MUTED, BG)
        inc = self.tm.incline()
        self.field("incval", 66, 100, 72, 32, "--" if inc is None else "%.1f" % inc, 2, INC, BG, "c")
        hr = self.hr.status() if self.hr else "off"
        if self.hr and self.hr.fresh():
            hr += " %d bpm" % self.hr.bpm
        self.field("hr", 40, 140, 182, 32, hr, 1, TEXT, BG)
        self.field("detail", 4, 180, 312, 12, (self.detail + "  " if self.detail else "") +
                   "%d run(s) waiting" % self.pending, 1, MUTED, BG)

    # ---------------------------------------------------------------- recording
    def dist_cm(self):
        return int((self.tm.total_m() - self.base_m) * 100)

    def record_sample(self, now):
        t = time.ticks_diff(now, self.run_start) // 1000
        if self.stats.samples and t <= self.stats.last_t:
            return
        g = max(-40.0, min(40.0, self.grade))
        dist, spd, gr, b = self.dist_cm(), int(self.speed_ms * 1000), int(round(g * 100)), self.bpm()
        self.raw.write(fit.pack_sample(t, dist, spd, gr, b))
        self.stats.add(t, dist, spd, gr, b, config.BODY_WEIGHT_KG)
        if self.stats.samples % 10 == 0:
            self.raw.flush()                   # a power cut loses at most 10 s

    def start_run(self, now):
        self.run_start = self.move_since
        self.base_m = self.move_m
        elapsed = time.ticks_diff(now, self.run_start) // 1000
        self.start_unix = net.unix_now() - elapsed if net.clock_set() else 0
        self.raw = open(RAW, "wb")
        self.raw.write(fit.pack_header(self.start_unix))
        self.stats = fit.Stats()
        self.state = RUNNING
        self.stop_since = None
        self.last_sample = now
        self.record_sample(now)
        print("run started")

    def finish_run(self):
        self.raw.close()
        self.raw = None
        self.state = IDLE
        self.move_since = None
        if self.stats.samples < config.MIN_RUN_SECONDS:
            os.remove(RAW)
            self.say("Too short-not saved", WARN)
            return
        path = self.next_run_path()
        os.rename(RAW, path)
        if not self.start_unix:
            self.fix_path, self.fix_start = path, self.run_start
        self.pending = len(self.pending_runs())
        print("run saved: %d s, %.2f km" % (self.stats.samples, self.stats.dist_cm / 100000))
        self.upload_pending()

    def recover(self):
        """A run interrupted by a power cut or reset: keep it if it's long enough."""
        if not exists(RAW):
            return
        n = (os.stat(RAW)[6] - fit.HEADER_SIZE) // fit.SAMPLE_SIZE
        if n >= config.MIN_RUN_SECONDS:
            os.rename(RAW, self.next_run_path())
            print("recovered an interrupted run")
        else:
            os.remove(RAW)

    def update_state(self, now):
        moving = self.speed_ms * 3.6 > config.START_SPEED_KMH
        if self.state == IDLE:
            if not moving:
                self.move_since = None
            elif self.move_since is None:
                self.move_since, self.move_m = now, self.tm.total_m()
            elif time.ticks_diff(now, self.move_since) >= config.START_DELAY_S * 1000:
                self.start_run(now)
        elif self.state == RUNNING:
            if moving:
                self.stop_since = None
            elif self.stop_since is None:
                self.stop_since = now
            elif time.ticks_diff(now, self.stop_since) >= config.PAUSE_DELAY_S * 1000:
                self.state, self.paused_at = PAUSED, self.stop_since
        elif self.state == PAUSED:
            if moving:
                self.state, self.stop_since, self.last_sample = RUNNING, None, now
            elif time.ticks_diff(now, self.paused_at) >= config.AUTO_FINISH_MIN * 60000:
                self.finish_run()

    # ---------------------------------------------------------------- uploads
    def upload_pending(self):
        runs = self.pending_runs()
        self.pending = len(runs)
        if not runs:
            return
        if self.hr:
            self.hr.suspend()                  # frees memory for TLS
        gc.collect()
        self.show_now("Connecting WiFi...", WARN)
        if not net.wifi_on():
            net.wifi_off()
            if self.hr:
                self.hr.resume()
            self.say("No WiFi - saved", WARN)
            self.detail = "Will upload later"
            return
        if self.fix_path and net.clock_set():
            start = net.unix_now() - time.ticks_diff(time.ticks_ms(), self.fix_start) // 1000
            with open(self.fix_path, "r+b") as f:
                f.write(fit.pack_header(start))
            self.fix_path = None
        serial = int.from_bytes(machine.unique_id()[-4:], "big")
        done, err = 0, ""
        for i, path in enumerate(runs):
            with open(path, "rb") as f:
                hdr = f.read(fit.HEADER_SIZE)
            if len(hdr) < fit.HEADER_SIZE or struct.unpack(fit.HEADER, hdr)[0] != fit.RAW_MAGIC:
                os.remove(path)                # not one of ours
                continue
            start = struct.unpack(fit.HEADER, hdr)[1]
            if not start:
                if not net.clock_set():
                    err = "clock not set"
                    continue
                # Recorded before the clock was ever set, and the CYD restarted since: best guess.
                n = (os.stat(path)[6] - fit.HEADER_SIZE) // fit.SAMPLE_SIZE
                start = net.unix_now() - n - 600
            self.show_now("Uploading %d of %d" % (i + 1, len(runs)), WARN)
            try:
                with open(path, "rb") as raw, open(OUT, "w+b") as out:
                    raw.seek(fit.HEADER_SIZE)
                    st = fit.build(raw, out, start, config.BODY_WEIGHT_KG, net.tz_offset(start), serial)
            except Exception as e:
                err = "FIT: %s" % e
                continue
            if st is None:
                os.remove(path)                # no samples
                continue
            gc.collect()
            r = net.upload(OUT, config.ACTIVITY_NAME, "cyd-%d" % start, self.s)
            os.remove(OUT)
            if r == "ok":
                os.remove(path)
                done += 1
            else:
                err = "API key rejected" if r == "auth" else net.last_error
                if r == "auth":
                    break
        self.save()                            # remembers which root certificate worked
        net.wifi_off()
        if self.hr:
            self.hr.resume()
        self.pending = len(self.pending_runs())
        if not self.pending:
            self.say("Uploaded!", ACCENT, 60000)
            self.detail = "Last upload OK (%d run%s)" % (done, "" if done == 1 else "s")
        else:
            self.say("Upload failed", REC, 60000)
            self.detail = err[:38]
        print("upload:", self.detail)

    # ---------------------------------------------------------------- touch
    def calibrate_touch(self):
        pts = []
        for sx, sy in ((20, 20), (300, 20), (20, 220)):
            self.d.fill(BG)
            self.d.text("Tap the cross", 108, 112, TEXT, BG, 1)
            self.d.fill_rect(sx - 10, sy - 1, 21, 3, ACCENT)
            self.d.fill_rect(sx - 1, sy - 10, 3, 21, ACCENT)
            while self.t.raw() is None:
                time.sleep_ms(20)
            xs, ys = [], []
            t0 = time.ticks_ms()
            while time.ticks_diff(time.ticks_ms(), t0) < 400:
                r = self.t.raw()
                if r:
                    xs.append(r[0])
                    ys.append(r[1])
                time.sleep_ms(10)
            while self.t.raw() is not None:
                time.sleep_ms(20)
            if xs:
                pts.append(((sx, sy), (sum(xs) // len(xs), sum(ys) // len(ys))))
        try:
            self.t.calibrate(pts)
        except (ValueError, ZeroDivisionError):
            self.d.text("Didn't work - try again", 72, 140, REC, BG, 1)
            time.sleep_ms(1000)
            return self.calibrate_touch()

    def on_tap(self, p):
        tm = self.tm
        if self.screen == MAIN:
            if B_SETUP.hit(p):
                self.open_screen(SETUP)
            elif B_FINISH.hit(p) and self.state == IDLE and self.pending:
                self.upload_pending()
            elif tm.simulated:
                step = 0.804672 if self.mph else 0.5
                if B_S_DN.hit(p):
                    tm.nudge_speed(-step)
                elif B_S_UP.hit(p):
                    tm.nudge_speed(step)
                elif B_I_DN.hit(p):
                    tm.nudge_incline(-0.5)
                elif B_I_UP.hit(p):
                    tm.nudge_incline(0.5)
                elif B_AUTO.hit(p):
                    if tm.program_running():
                        tm.stop()
                    else:
                        tm.start_program()
            return
        if B_DONE.hit(p):
            self.open_screen(MAIN)
        elif B_CAL_DN.hit(p) or B_CAL_UP.hit(p):
            step = 0.804672 if self.mph else 0.5
            self.cal_kmh = max(2.0, min(25.0, self.cal_kmh + (step if B_CAL_UP.hit(p) else -step)))
        elif B_CAL.hit(p) and not tm.simulated and self.cal_start is None:
            self.cal_start, self.cal_m = time.ticks_ms(), tm.speed.pulses()
        elif B_ZERO.hit(p) and not tm.simulated and tm.tilt.ok:
            tm.tilt.zero = tm.tilt.raw_deg()
            self.s["inc_zero"] = tm.tilt.zero
            self.save()
        elif B_FLIP.hit(p) and not tm.simulated:
            tm.tilt.flip = not tm.tilt.flip
            self.s["inc_flip"] = tm.tilt.flip
            self.save()
        elif B_FORGET.hit(p) and self.hr:
            self.hr.forget()
        elif B_UNITS.hit(p):
            self.mph = not self.mph
            self.s["mph"] = self.mph
            self.save()
            self.open_screen(SETUP)
        elif B_UPLOAD.hit(p) and self.state == IDLE:
            self.upload_pending()
        elif B_TOUCH.hit(p):
            self.calibrate_touch()
            self.open_screen(SETUP)

    def handle_touch(self, now):
        p = self.t.get()
        if p and not self.was_touched:
            self.hold_start = now
            self.on_tap(p)
        # Finishing needs a 1.5 s hold, so a sweaty brush of the screen can't end the run.
        if p and self.screen == MAIN and self.state != IDLE and B_FINISH.hit(p):
            held = time.ticks_diff(now, self.hold_start)
            b = B_FINISH
            self.d.fill_rect(b.x + 6, b.y + b.h - 7, (b.w - 12) * min(held, 1500) // 1500, 4, TEXT)
            if held >= 1500:
                self.finish_run()
                while self.t.raw():
                    time.sleep_ms(20)
                p = None
        elif self.was_touched and not p and self.screen == MAIN:
            self.cache.pop("finish", None)     # redraw the button (clears the progress bar)
        self.was_touched = bool(p)

    # ---------------------------------------------------------------- main loop
    def tick(self, now):
        self.speed_ms = self.tm.mps()
        inc = self.tm.incline()
        self.grade = inc if inc is not None else 0.0
        if config.SIM_HR:                      # effort-driven fake heart rate
            target = 60 + self.speed_ms * 3.6 * 7 + self.grade * 3
            self.sim_bpm += (target - self.sim_bpm) * 0.01
        self.update_state(now)
        if self.cal_start is not None and time.ticks_diff(now, self.cal_start) >= 20000:
            secs = time.ticks_diff(now, self.cal_start) / 1000
            rate = (self.tm.speed.pulses() - self.cal_m) / secs
            self.cal_start = None
            if rate > 0.5:
                self.tm.speed.mpp = self.cal_kmh / 3.6 / rate
                self.s["mpp"] = self.tm.speed.mpp
                self.save()
                self.detail = "Speed calibrated"
            else:
                self.detail = "No pulses: belt moving? sensor wired?"
        if self.screen == MAIN:
            self.render_main(now)
        else:
            self.render_setup(now)

    def run(self):
        last_tick = time.ticks_ms()
        while True:
            now = time.ticks_ms()
            self.tm.update()
            if self.hr:
                self.hr.poll()
            if time.ticks_diff(now, last_tick) >= 250:
                last_tick = now
                self.tick(now)
            if self.state == RUNNING and time.ticks_diff(now, self.last_sample) >= 1000:
                behind = time.ticks_diff(now, self.last_sample) > 2000
                self.last_sample = now if behind else time.ticks_add(self.last_sample, 1000)
                self.record_sample(now)
            self.handle_touch(now)
            time.sleep_ms(10)


App().run()
