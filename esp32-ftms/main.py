# ESP32 treadmill bridge: reads belt speed + incline (or emulates a treadmill) and broadcasts them
# as a standard Bluetooth smart treadmill (FTMS). The phone app records the run and uploads it.
#
# Blue LED: short flash every 2 s = waiting for the phone, on = connected, fast flashing = calibrating.
# BOOT button:  emulator - press to start/stop the built-in workout
#               emulator with the real MPU-6050 (REAL_INCLINE) - hold 3 s (1 flash) and let go,
#                                with the sensor level, to zero the incline
#               real sensors - press with the treadmill at 0 % to zero the incline;
#                              hold 3 s with the belt at CAL_SPEED_KMH to calibrate speed (20 s)
#               hold 8 s - forget the heart-rate strap and pair with the next one found
import json
import struct
import time
from machine import Pin
import config
import ftms
from hr import HeartRate
from sensors import RealTreadmill, SimTreadmill, Tilt

SETTINGS = "settings.json"


def load():
    try:
        with open(SETTINGS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(s):
    with open(SETTINGS, "w") as f:
        json.dump(s, f)


settings = load()
if config.SIMULATE:
    tm = SimTreadmill(settings, Tilt() if getattr(config, "REAL_INCLINE", False) else None)
else:
    tm = RealTreadmill(settings)
real_tilt = getattr(tm, "tilt", None)          # the MPU-6050, when it's in use and answering
led = Pin(config.LED_PIN, Pin.OUT, value=0)
button = Pin(config.BUTTON_PIN, Pin.IN, Pin.PULL_UP)

# what we report: distance and elevation since the last reset, time spent with the belt moving
counters = {"base_m": tm.total_m(), "elapsed": 0.0, "up": 0.0, "down": 0.0}
announced = {"kmh": 0.0, "inc": 0.0}       # last targets the phone knows about


def reset_counters():
    counters.update(base_m=tm.total_m(), elapsed=0.0, up=0.0, down=0.0)


def on_control(op, p):
    """FTMS control point (emulator only): the phone sets speed/incline, starts and stops."""
    if op == ftms.OP_REQUEST_CONTROL:
        return ftms.OK
    if op == ftms.OP_RESET:
        tm.stop()
        reset_counters()
        return ftms.OK
    if op == ftms.OP_SPEED:
        if len(p) < 2:
            return ftms.INVALID_PARAMETER
        tm.set_speed(struct.unpack("<H", p[:2])[0] / 100)
        announced["kmh"] = tm.target_kmh
        return ftms.OK
    if op == ftms.OP_INCLINE:
        if tm.tilt:
            return ftms.NOT_SUPPORTED          # the incline comes from the MPU-6050
        if len(p) < 2:
            return ftms.INVALID_PARAMETER
        tm.set_incline(struct.unpack("<h", p[:2])[0] / 10)
        announced["inc"] = tm.target_inc
        return ftms.OK
    if op == ftms.OP_START:
        return ftms.OK                         # the phone follows up with a target speed
    if op == ftms.OP_STOP:
        tm.stop()
        announced["kmh"] = 0.0
        return ftms.OK
    return ftms.NOT_SUPPORTED


bt = ftms.Ftms(config.DEVICE_NAME, tm.simulated, on_control, config, incline_control=not real_tilt)
print("advertising as", config.DEVICE_NAME,
      ("(emulated speed, incline from the MPU-6050)" if real_tilt else "(emulated)") if tm.simulated else "")
hr = None
if config.HR_STRAP:
    hr = HeartRate(bt.ble, settings, lambda: save(settings))
    bt.central_irq = hr._irq

# ---------------------------------------------------------------- BOOT button + calibration
cal = None                                     # (start ticks, start pulses) while calibrating speed


def short_press():
    if tm.simulated:
        if tm.program_running():
            tm.stop()
            print("workout stopped")
        else:
            tm.start_program()                 # speed changes reach the phone as status updates
            print("workout started")
    elif tm.tilt.ok:
        zero_incline()


def zero_incline():
    tm.tilt.zero = tm.tilt.raw_deg()
    settings["inc_zero"] = tm.tilt.zero
    save(settings)
    print("incline zeroed")
    flash(3)


def long_press():
    global cal
    if tm.simulated:
        if real_tilt:
            flash(1)                           # let go now to zero the incline (on release)
    else:
        cal = (time.ticks_ms(), tm.speed.pulses())
        print("calibrating speed: keep the belt at %.1f km/h for 20 s" % config.CAL_SPEED_KMH)


def finish_calibration(now):
    global cal
    secs = time.ticks_diff(now, cal[0]) / 1000
    rate = (tm.speed.pulses() - cal[1]) / secs
    cal = None
    if rate > 0.5:
        tm.speed.mpp = config.CAL_SPEED_KMH / 3.6 / rate
        settings["mpp"] = tm.speed.mpp
        save(settings)
        print("speed calibrated: %.4f m per pulse" % tm.speed.mpp)
        flash(3)
    else:
        print("no pulses - is the belt moving and the sensor wired?")
        flash(10)


def flash(n):
    for _ in range(n):
        led(1)
        time.sleep_ms(120)
        led(0)
        time.sleep_ms(120)


# ---------------------------------------------------------------- main loop
pressed_at = None
long_done = False
last_send = last_tick = time.ticks_ms()
last_m = tm.total_m()

while True:
    now = time.ticks_ms()
    tm.update()
    if hr:
        hr.poll()

    # button (active low)
    if not button():
        if pressed_at is None:
            pressed_at, long_done = now, False
        elif not long_done and time.ticks_diff(now, pressed_at) > 3000:
            long_done = True
            long_press()
        elif long_done != "forget" and time.ticks_diff(now, pressed_at) > 8000 and hr:
            long_done = "forget"
            cal = None                         # it was a forget, not a calibration
            hr.forget()
            print("heart-rate strap forgotten: pairing with the next one found")
            flash(5)
    elif pressed_at is not None:
        if not long_done and time.ticks_diff(now, pressed_at) > 50:
            short_press()
        elif long_done is True and tm.simulated and real_tilt:
            zero_incline()                     # held 3-8 s
        pressed_at = None

    # elapsed time and elevation, integrated 4x a second
    if time.ticks_diff(now, last_tick) >= 250:
        dt = time.ticks_diff(now, last_tick) / 1000
        last_tick = now
        m = tm.total_m()
        moved, last_m = m - last_m, m
        if tm.mps() > 0.2:
            counters["elapsed"] += dt
        inc = tm.incline() or 0.0
        if inc > 0:
            counters["up"] += moved * inc / 100
        else:
            counters["down"] -= moved * inc / 100
        if cal is not None and time.ticks_diff(now, cal[0]) >= 20000:
            finish_calibration(now)

    # the emulator's workout changed speed/incline by itself: tell the phone, like a console would
    if tm.simulated:
        if abs(tm.target_kmh - announced["kmh"]) > 0.01:
            announced["kmh"] = tm.target_kmh
            bt.status(b"\x05" + struct.pack("<H", int(tm.target_kmh * 100)))
        if not real_tilt and abs(tm.target_inc - announced["inc"]) > 0.01:
            announced["inc"] = tm.target_inc
            bt.status(b"\x06" + struct.pack("<h", int(tm.target_inc * 10)))

    # Treadmill Data once a second
    if time.ticks_diff(now, last_send) >= 1000:
        last_send = now
        inc = tm.incline() or 0.0
        bpm = hr.bpm if hr and hr.fresh() else None
        bt.send(ftms.treadmill_data(tm.mps() * 3.6, tm.total_m() - counters["base_m"], inc,
                                    counters["up"], counters["down"], counters["elapsed"], bpm))
        if bpm:
            bt.heart_rate(bpm)

    # LED
    if cal is not None:
        led((now // 100) % 2)
    elif bt.connected():
        led(1)
    else:
        led(now % 2000 < 80)

    time.sleep_ms(20)
