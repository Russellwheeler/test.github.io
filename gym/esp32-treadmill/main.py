# ESP32-C3 treadmill sensor
# MicroPython - measures belt speed with a proximity sensor on the front roller, incline with an
# MPU6050, and sends both over Bluetooth LE.
#
# It shows up as a standard Bluetooth "FTMS" treadmill, so as well as the Gym app it also works with
# Zwift, Kinomap and similar apps. A second, private service carries the raw numbers and settings
# the Gym app uses for calibration.
#
# Wiring (ESP32-C3 SuperMini, other C3 boards are the same GPIO numbers):
#   NJK-5002C Hall sensor (NPN, normally open), sensing the magnet glued to the front roller pulley:
#       brown -> 5V,  blue -> GND,
#       black -> Schottky diode (e.g. 1N5819 or BAT85), stripe end to the black wire -> GPIO3
#       plus a 10k resistor from GPIO3 to 3V3
#   (many NJK-5002Cs pull their output up to 5V inside; the diode stops that reaching the 3.3V pin)
#   MPU6050 (GY-521):  VCC -> 3V3,  GND -> GND,  SDA -> GPIO5,  SCL -> GPIO6
#
# Commands (sent by the phone app, text):
#   MPP=<metres>   distance the belt moves per sensor pulse
#   SPD=<km/h>     treadmill is running at this speed now: work out MPP from the pulses
#   LEVEL          treadmill is at 0% incline now: remember this as level
#   FLIP           incline reads the wrong way round: reverse it
#   ZERO           reset the distance counter
#   RESET          forget all settings

import bluetooth
import json
import math
import struct
import time
from machine import I2C, Pin
from micropython import const

# ---------------------------------------------------------------- settings
SENSOR_PIN = 3
SDA_PIN = 5
SCL_PIN = 6
LED_PIN = 8           # the on-board LED is on GPIO8 on the C3 SuperMini and SuperMini Plus
LED_RGB = True        # True: colour (WS2812) LED, as on the SuperMini Plus
                      # False: plain blue LED, as on the basic SuperMini (lit when the pin is low)
LED_BRIGHTNESS = 25   # colour LED brightness, 1-255 (these LEDs are very bright)
DEVICE_NAME = "Treadmill-C3"
LOOP_MS = 50          # 20 times a second
SEND_MS = 250         # send to the phone 4 times a second
DEBOUNCE_US = 3000    # ignore pulses closer together than this (sensor bounce)
STOP_AFTER_MS = 2500  # no pulse for this long = belt stopped
SPEED_WINDOW_MS = 1500  # average the speed over pulses in this window
INCLINE_SMOOTHING = 0.04  # treadmills shake a lot, so smooth the incline heavily
SETTINGS_FILE = "treadmill.json"
DEFAULTS = {"mpp": 0.157, "level": 0.0, "flip": False, "levelled": False}

# private service for the Gym app
SERVICE_UUID = bluetooth.UUID("6d710001-5b3e-4f0a-9c55-2a7e1f0c7a11")
DATA_UUID = bluetooth.UUID("6d710002-5b3e-4f0a-9c55-2a7e1f0c7a11")   # notify
CMD_UUID = bluetooth.UUID("6d710003-5b3e-4f0a-9c55-2a7e1f0c7a11")    # write
# standard Fitness Machine Service
FTMS_UUID = bluetooth.UUID(0x1826)
FTMS_FEATURE_UUID = bluetooth.UUID(0x2ACC)
FTMS_TREADMILL_UUID = bluetooth.UUID(0x2ACD)


# ---------------------------------------------------------------- status LED
#   colour LED:  slow blue blink   = waiting for the phone
#                green             = connected
#                amber             = connected, but no incline sensor found
#                cyan flicker      = a pulse from the belt sensor (each pass of the magnet)
#   plain LED:   on when connected, flickers with belt pulses when not
OFF, BLUE, GREEN, AMBER, CYAN = (0, 0, 0), (0, 0, 1), (0, 1, 0), (1, 0.45, 0), (0, 1, 1)


class StatusLed:
    def __init__(self):
        self.np = None
        self.pin = Pin(LED_PIN, Pin.OUT)
        self.last = None
        if LED_RGB:
            try:
                from neopixel import NeoPixel
                self.np = NeoPixel(self.pin, 1)
            except ImportError:
                print("No neopixel module: using the LED as a plain LED")

    def show(self, colour):
        if colour == self.last:
            return
        self.last = colour
        if self.np:
            self.np[0] = tuple(int(c * LED_BRIGHTNESS) for c in colour)
            self.np.write()
        else:
            self.pin.value(0 if colour != OFF else 1)     # plain LED is lit when the pin is low


# ---------------------------------------------------------------- settings file
def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE) as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    return s


def save_settings():
    with open(SETTINGS_FILE, "w") as f:
        json.dump(settings, f)


settings = load_settings()


# ---------------------------------------------------------------- belt sensor
class BeltSensor:
    """Counts pulses from the proximity sensor. Each pulse = settings['mpp'] metres of belt."""

    def __init__(self, pin_no):
        self.pin = Pin(pin_no, Pin.IN, Pin.PULL_UP)
        self.count = 0
        self.last_us = time.ticks_us()
        self.times = [0] * 64      # ring buffer of recent pulse times (ms)
        self.idx = 0
        self.pin.irq(trigger=Pin.IRQ_FALLING, handler=self._pulse)

    def _pulse(self, pin):
        now = time.ticks_us()
        if time.ticks_diff(now, self.last_us) < DEBOUNCE_US:
            return
        self.last_us = now
        self.count += 1
        self.times[self.idx] = time.ticks_ms()
        self.idx = (self.idx + 1) % 64

    def rate(self):
        """Pulses per second, averaged over the last SPEED_WINDOW_MS (0 when stopped)."""
        now = time.ticks_ms()
        newest = self.times[(self.idx - 1) % 64]
        if self.count < 2 or time.ticks_diff(now, newest) > STOP_AFTER_MS:
            return 0.0
        # walk back through recent pulses inside the window
        n, oldest = 0, newest
        for i in range(2, min(self.count, 64) + 1):
            t = self.times[(self.idx - i) % 64]
            if time.ticks_diff(newest, t) > SPEED_WINDOW_MS:
                if n == 0:          # slow belt: only one gap in the window, use it
                    n, oldest = 1, t
                break
            n, oldest = n + 1, t
        span = time.ticks_diff(newest, oldest)
        if n == 0 or span <= 0:
            return 0.0
        r = n * 1000 / span
        # if the belt is slowing, the time since the last pulse is already longer than the gaps
        since = time.ticks_diff(now, newest)
        if since > 1000 / r:
            r = 1000 / since
        return r


# ---------------------------------------------------------------- incline sensor
class InclineSensor:
    """MPU6050 accelerometer fixed to the treadmill frame, X arrow pointing to the front."""

    def __init__(self, i2c, addr):
        self.i2c, self.addr = i2c, addr
        i2c.writeto_mem(addr, 0x6B, b"\x00")     # wake up
        i2c.writeto_mem(addr, 0x1C, b"\x00")     # +-2 g
        i2c.writeto_mem(addr, 0x1A, b"\x06")     # strongest built-in low-pass filter (5 Hz)
        self.angle = None
        print("Incline sensor: MPU6050 found at", hex(addr))

    def raw_angle(self):
        ax, ay, az = struct.unpack(">hhh", self.i2c.readfrom_mem(self.addr, 0x3B, 6))
        return math.degrees(math.atan2(ax, math.sqrt(ay * ay + az * az)))

    def update(self):
        a = self.raw_angle()
        if self.angle is None:
            self.angle = a
        else:
            self.angle += INCLINE_SMOOTHING * (a - self.angle)

    def degrees(self):
        """Deck angle in degrees, 0 = level."""
        if self.angle is None:
            return 0.0
        d = self.angle - settings["level"]
        return -d if settings["flip"] else d


def find_incline_sensor():
    pairs = [(SDA_PIN, SCL_PIN), (SCL_PIN, SDA_PIN), (8, 9), (4, 5), (5, 4), (6, 7), (7, 6), (0, 1), (1, 0),
             (20, 21), (21, 20)]
    for sda, scl in pairs:
        if SENSOR_PIN in (sda, scl):
            continue
        try:
            i2c = I2C(0, sda=Pin(sda), scl=Pin(scl), freq=100000)
            for addr in (0x68, 0x69):
                if addr in i2c.scan():
                    print("MPU6050 found with SDA=GPIO{} SCL=GPIO{}".format(sda, scl))
                    return InclineSensor(i2c, addr)
        except Exception:
            pass
    print("Incline sensor: none found (incline will read 0). Check SDA->GPIO5, SCL->GPIO6, VCC->3V3")
    return None


# ---------------------------------------------------------------- Bluetooth LE
_IRQ_CENTRAL_CONNECT = const(1)
_IRQ_CENTRAL_DISCONNECT = const(2)
_IRQ_GATTS_WRITE = const(3)
_FLAG_READ = const(0x0002)
_FLAG_WRITE_NO_RESPONSE = const(0x0004)
_FLAG_WRITE = const(0x0008)
_FLAG_NOTIFY = const(0x0010)


def _adv_field(kind, data):
    return bytes([len(data) + 1, kind]) + data


class TreadmillBLE:
    def __init__(self, on_command):
        self.on_command = on_command
        self.conns = set()
        self.ble = bluetooth.BLE()
        self.ble.active(True)
        self.ble.config(gap_name=DEVICE_NAME)
        self.ble.irq(self._irq)
        ftms = (FTMS_UUID, (
            (FTMS_FEATURE_UUID, _FLAG_READ),
            (FTMS_TREADMILL_UUID, _FLAG_NOTIFY),
        ))
        own = (SERVICE_UUID, (
            (DATA_UUID, _FLAG_READ | _FLAG_NOTIFY),
            (CMD_UUID, _FLAG_WRITE | _FLAG_WRITE_NO_RESPONSE),
        ))
        ((self.h_feature, self.h_tread), (self.h_data, self.h_cmd)) = self.ble.gatts_register_services((ftms, own))
        # features: total distance (bit 2) and inclination (bit 3); no target settings
        self.ble.gatts_write(self.h_feature, struct.pack("<II", 0b1100, 0))
        self.adv = (_adv_field(0x01, b"\x06")
                    + _adv_field(0x03, struct.pack("<H", 0x1826))
                    + _adv_field(0x16, struct.pack("<HBH", 0x1826, 0x01, 0x0001))  # available, treadmill
                    + _adv_field(0x09, DEVICE_NAME.encode()))
        self.resp = _adv_field(0x07, bytes(SERVICE_UUID))
        self.advertise()

    def advertise(self):
        self.ble.gap_advertise(100000, adv_data=self.adv, resp_data=self.resp)
        print("Bluetooth: advertising as", DEVICE_NAME)

    def _irq(self, event, data):
        if event == _IRQ_CENTRAL_CONNECT:
            self.conns.add(data[0])
            print("Bluetooth: connected")
        elif event == _IRQ_CENTRAL_DISCONNECT:
            self.conns.discard(data[0])
            print("Bluetooth: disconnected")
            self.advertise()
        elif event == _IRQ_GATTS_WRITE:
            if data[1] == self.h_cmd:
                self.on_command(bytes(self.ble.gatts_read(self.h_cmd)).decode().strip())

    def _notify(self, handle, payload):
        self.ble.gatts_write(handle, payload)
        for c in list(self.conns):
            try:
                self.ble.gatts_notify(c, handle)
            except OSError:
                pass

    def send(self, speed_kmh, distance_m, grade, angle, own_payload):
        if not self.conns:
            return
        # FTMS Treadmill Data: flags = total distance (bit 2) + inclination and ramp angle (bit 3)
        d = int(distance_m) & 0xFFFFFF
        tread = struct.pack("<HHHBhh", 0x000C, int(speed_kmh * 100), d & 0xFFFF, d >> 16,
                            int(grade * 10), int(angle * 10))
        self._notify(self.h_tread, tread)
        self._notify(self.h_data, own_payload)


# ---------------------------------------------------------------- main
pending = []


def handle(text):
    global settings
    t = text.upper()
    print("Command:", text)
    try:
        if t.startswith("MPP="):
            v = float(t[4:])
            if 0.01 <= v <= 5:
                settings["mpp"] = v
                save_settings()
        elif t.startswith("SPD="):
            kmh = float(t[4:])
            r = belt.rate()
            if r <= 0 or kmh <= 0:
                print("Calibration failed: the belt must be moving")
            else:
                settings["mpp"] = round(kmh / 3.6 / r, 5)
                save_settings()
                print("Metres per pulse is now", settings["mpp"])
        elif t == "LEVEL":
            if incline and incline.angle is not None:
                settings["level"] = incline.angle
                settings["levelled"] = True
                save_settings()
                print("Level saved")
        elif t == "FLIP":
            settings["flip"] = not settings["flip"]
            save_settings()
        elif t == "ZERO":
            belt.count = 0
        elif t == "RESET":
            settings = dict(DEFAULTS)
            save_settings()
    except ValueError:
        print("Bad value:", text)


led = StatusLed()
belt = BeltSensor(SENSOR_PIN)
incline = find_incline_sensor()
ble = TreadmillBLE(pending.append)


def main():
    last_send = last_print = 0
    tick = 0
    last_count = 0
    while True:
        while pending:
            handle(pending.pop(0))

        if incline:
            try:
                incline.update()
            except OSError as e:
                print("Incline read error:", e)

        pulsed = belt.count != last_count
        last_count = belt.count
        if pulsed and tick % 2 == 0:
            led.show(CYAN)
        elif ble.conns:
            led.show(GREEN if incline else AMBER)
        elif LED_RGB:
            led.show(BLUE if tick % 40 < 3 else OFF)     # short blink every 2 seconds
        else:
            led.show(OFF)

        now = time.ticks_ms()
        if time.ticks_diff(now, last_send) >= SEND_MS:
            last_send = now
            rate = belt.rate()
            speed = rate * settings["mpp"] * 3.6
            dist = belt.count * settings["mpp"]
            angle = incline.degrees() if incline else 0.0
            grade = math.tan(math.radians(angle)) * 100
            # private packet (16 bytes, little endian):
            #   uint16 speed km/h*100, int16 grade %*10, uint32 pulse count, uint32 metres per pulse*1e6,
            #   uint16 pulse rate Hz*100, uint8 flags, uint8 spare
            #   flags: bit0 incline sensor fitted, bit1 levelled, bit2 incline reversed
            flags = (1 if incline else 0) | (2 if settings["levelled"] else 0) | (4 if settings["flip"] else 0)
            own = struct.pack("<HhIIHBB", int(speed * 100), int(grade * 10), belt.count,
                              int(settings["mpp"] * 1000000), int(rate * 100), flags, 0)
            ble.send(speed, dist, grade, angle, own)
            if time.ticks_diff(now, last_print) > 1000:
                last_print = now
                print("Speed {:5.2f} km/h  incline {:5.1f}%  distance {:7.1f} m  pulses {}  ({:.2f}/s)".format(
                    speed, grade, dist, belt.count, rate))

        tick += 1
        time.sleep_ms(LOOP_MS)


main()
