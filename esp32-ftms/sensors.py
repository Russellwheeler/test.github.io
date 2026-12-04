# Belt speed and incline. Real sensors (pulse input + MPU-6050) or an emulated treadmill.
# Both expose the same interface:
#   update()            call every ~20-250 ms
#   mps()               belt speed, m/s
#   total_m()           distance since boot, metres (only ever increases)
#   incline()           incline, %  (None if there's no tilt sensor)
import math
import struct
import time
from array import array
from machine import I2C, Pin
import config


# ---------------------------------------------------------------- real sensors
class PulseSpeed:
    """Reed switch / hall / optical sensor: one pulse per roller (or flywheel) turn."""

    def __init__(self, m_per_pulse):
        self.mpp = m_per_pulse
        self.times = array("l", [0] * 64)      # ticks_us of the last 64 pulses
        self.count = 0
        self.last = 0
        # GPIO 34-39 have no internal pull-up (fit a 10k resistor to 3V3); others use the internal one.
        pull = None if config.SPEED_PIN >= 34 else Pin.PULL_UP
        pin = Pin(config.SPEED_PIN, Pin.IN, pull)
        try:
            pin.irq(trigger=Pin.IRQ_FALLING, handler=self._irq, hard=True)
        except TypeError:
            pin.irq(trigger=Pin.IRQ_FALLING, handler=self._irq)

    def _irq(self, _):
        now = time.ticks_us()
        if time.ticks_diff(now, self.last) < config.SPEED_DEBOUNCE_US:
            return
        self.last = now
        self.times[self.count & 63] = now
        self.count += 1

    def rate(self):
        """Pulses per second averaged over up to the last 2 s (0 when stopped)."""
        n = self.count
        t = self.times
        if n < 2:
            return 0.0
        last = t[(n - 1) & 63]
        period = time.ticks_diff(last, t[(n - 2) & 63])
        age = time.ticks_diff(time.ticks_us(), last)
        if period > 3_000_000 or age > max(2_000_000, period * 2):
            return 0.0
        k, max_k = 1, min(n - 1, 60)
        while k < max_k and time.ticks_diff(last, t[(n - 2 - k) & 63]) <= 2_000_000:
            k += 1
        span = time.ticks_diff(last, t[(n - 1 - k) & 63])
        return k * 1e6 / span if span > 0 else 0.0

    def mps(self):
        return self.rate() * self.mpp

    def total_m(self):
        return self.count * self.mpp

    def pulses(self):
        return self.count


CHIPS = {0x68: "MPU-6050", 0x70: "MPU-6500", 0x71: "MPU-9250", 0x73: "MPU-9255", 0x98: "MPU-6050 clone"}


class Tilt:
    """MPU-6050 accelerometer fixed to the deck. Heavily smoothed: the deck shakes when you run."""

    def __init__(self):
        self.ok = False
        self.ax, self.ay, self.az = 0.0, 0.0, 1.0
        self.zero = 0.0
        self.flip = False
        self.last = time.ticks_ms()
        self.chip = None
        try:
            self.i2c = I2C(0, scl=Pin(config.I2C_SCL), sda=Pin(config.I2C_SDA), freq=400_000)
            self.i2c.writeto_mem(config.MPU_ADDR, 0x6B, b"\x00")   # wake
            time.sleep_ms(50)
            who = self.i2c.readfrom_mem(config.MPU_ADDR, 0x75, 1)[0]
            self.chip = CHIPS.get(who, "unknown MPU (WHO_AM_I 0x%02x)" % who)
            self.i2c.writeto_mem(config.MPU_ADDR, 0x1A, b"\x06")   # on-chip low-pass ~5 Hz
            self.i2c.writeto_mem(config.MPU_ADDR, 0x1C, b"\x00")   # +-2 g
            if who in (0x70, 0x71, 0x73):                            # MPU-6500/9250: accel has its own filter
                self.i2c.writeto_mem(config.MPU_ADDR, 0x1D, b"\x06")
            self.ok = True
            print("tilt sensor:", self.chip)
        except OSError:
            print("no MPU-6050 found at 0x%02x - check the wiring" % config.MPU_ADDR)

    def update(self):
        now = time.ticks_ms()
        dt = time.ticks_diff(now, self.last) / 1000
        if not self.ok or dt < 0.02:
            return
        self.last = now
        try:
            x, y, z = struct.unpack(">hhh", self.i2c.readfrom_mem(config.MPU_ADDR, 0x3B, 6))
        except OSError:
            return
        k = min(1.0, dt / 2.0)                  # ~2 s time constant
        self.ax += (x / 16384 - self.ax) * k
        self.ay += (y / 16384 - self.ay) * k
        self.az += (z / 16384 - self.az) * k

    def raw_deg(self):
        along, side = (self.ay, self.ax) if config.INCLINE_AXIS else (self.ax, self.ay)
        return math.degrees(math.atan2(along, math.sqrt(side * side + self.az * self.az)))

    def percent(self):
        if not self.ok:
            return None
        d = (self.raw_deg() - self.zero) * (-1 if self.flip else 1)
        return math.tan(math.radians(d)) * 100


class RealTreadmill:
    simulated = False

    def __init__(self, settings):
        self.speed = PulseSpeed(settings.get("mpp", config.DEFAULT_M_PER_PULSE))
        self.tilt = Tilt()
        self.tilt.zero = settings.get("inc_zero", 0.0)
        self.tilt.flip = config.INCLINE_FLIP

    def update(self):
        self.tilt.update()

    def mps(self):
        return self.speed.mps()

    def total_m(self):
        return self.speed.total_m()

    def incline(self):
        return self.tilt.percent()


# ---------------------------------------------------------------- emulated treadmill
# A built-in workout for testing without touching anything: (seconds, km/h, incline %).
# Ends with the belt stopped. Start it with the BOOT button.
PROGRAM = [(120, 6.0, 1.0)] + [(60, 12.0, 1.0), (60, 7.0, 1.0)] * 4 + \
          [(90, 8.0, 4.0), (90, 8.0, 7.0), (120, 5.0, 0.0), (0, 0.0, 0.0)]


class SimTreadmill:
    """Pretends to be a treadmill: the belt accelerates like a real one (about 1 km/h per second)
    and the incline motor moves about 0.5 % per second. Drive it from the phone app,
    or start PROGRAM with the BOOT button."""
    simulated = True

    def __init__(self, settings, tilt=None):
        # tilt: a working Tilt when the incline comes from the real MPU-6050 (config.REAL_INCLINE)
        self.tilt = tilt if tilt and tilt.ok else None
        if self.tilt:
            self.tilt.zero = settings.get("inc_zero", 0.0)
            self.tilt.flip = config.INCLINE_FLIP
        self.target_kmh = 0.0
        self.target_inc = 0.0
        self.kmh = 0.0
        self.inc = 0.0
        self.dist = 0.0
        self.last = time.ticks_ms()
        self.prog_start = None

    def update(self):
        if self.tilt:
            self.tilt.update()
        now = time.ticks_ms()
        dt = time.ticks_diff(now, self.last) / 1000
        if dt < 0.05:
            return
        self.last = now
        if self.prog_start is not None:
            el = time.ticks_diff(now, self.prog_start) / 1000
            for secs, kmh, inc in PROGRAM:
                if el < secs or secs == 0:
                    self.target_kmh, self.target_inc = kmh, inc
                    if secs == 0:
                        self.prog_start = None
                    break
                el -= secs
        self.kmh += max(-1.2 * dt, min(1.0 * dt, self.target_kmh - self.kmh))
        self.inc += max(-0.5 * dt, min(0.5 * dt, self.target_inc - self.inc))
        if self.kmh < 0.05:
            self.kmh = 0.0
        self.dist += self.kmh / 3.6 * dt

    def mps(self):
        if self.kmh <= 0:
            return 0.0
        wobble = 0.03 * math.sin(time.ticks_ms() / 700)   # a real belt is never perfectly steady
        return max(0.0, (self.kmh + wobble) / 3.6)

    def total_m(self):
        return self.dist

    def incline(self):
        if self.tilt:
            return self.tilt.percent()
        return round(self.inc * 2) / 2           # treadmills step in 0.5 %

    # commands from the phone (FTMS control point)
    def set_speed(self, kmh):
        self.prog_start = None
        self.target_kmh = max(0.0, min(20.0, kmh))

    def set_incline(self, pct):
        self.prog_start = None
        self.target_inc = max(-3.0, min(15.0, pct))

    def start_program(self):
        self.prog_start = time.ticks_ms()

    def stop(self):
        self.prog_start = None
        self.target_kmh = 0.0

    def program_running(self):
        return self.prog_start is not None
