# ESP32 Bluetooth digital compass
# MicroPython - reads a GY-273 magnetometer and sends the heading over Bluetooth LE.
#
# Wiring (GY-273 -> ESP32):  VCC -> 3V3,  GND -> GND,  SDA -> GPIO21,  SCL -> GPIO22
#
# Works with all three chips sold on GY-273 boards:
#   HMC5883L (I2C address 0x1E), QMC5883L (0x0D), QMC5883P (0x2C)
#
# Commands (sent by the phone app):
#   CAL         start calibration (rotate the board slowly in all directions for up to 60 s)
#   END         finish calibration early and save it
#   DEC=<deg>   set magnetic declination in degrees (east positive, west negative)
#   FLIP        reverse the turning direction if the compass turns the wrong way
#   RESET       forget calibration and settings
#   LEVEL       (only with an MPU6050 fitted) place the compass flat and still, then send this
#
# Optional: an MPU6050 (GY-521) on the same SDA/SCL wires adds tilt compensation. It is detected
# automatically. Mount it flat with its X/Y arrows pointing the same way as the GY-273 arrows.
#
# Holding the BOOT button for 1 second also starts calibration.

import bluetooth
import json
import math
import struct
import time
from machine import I2C, Pin
from micropython import const

# ---------------------------------------------------------------- settings
SDA_PIN = 21
SCL_PIN = 22
LED_PIN = 2          # blue LED on most ESP32 dev boards
BUTTON_PIN = 0       # the BOOT button
DEVICE_NAME = "ESP32-Compass"
LOOP_MS = 50          # read the sensor 20 times a second
SMOOTHING = 0.5       # 0.1 = very smooth but slow, 1.0 = no smoothing
CAL_SECONDS = 60      # safety limit; the app finishes calibration sooner
SETTINGS_FILE = "compass.json"

SERVICE_UUID = bluetooth.UUID("51ed0001-c94d-4fb6-b2d2-98295aa08dd0")
DATA_UUID = bluetooth.UUID("51ed0002-c94d-4fb6-b2d2-98295aa08dd0")   # notify: readings
CMD_UUID = bluetooth.UUID("51ed0003-c94d-4fb6-b2d2-98295aa08dd0")    # write: commands


# ---------------------------------------------------------------- magnetometer
class Magnetometer:
    def __init__(self, i2c):
        self.i2c = i2c
        found = i2c.scan()
        print("I2C devices found:", [hex(a) for a in found])
        if 0x0D in found:
            self.chip, self.addr = "QMC5883L", 0x0D
            self._w(0x0B, 0x01)        # set/reset period (recommended by datasheet)
            self._w(0x09, 0x1D)        # continuous, 200 Hz, 8 gauss, 512 oversampling
        elif 0x2C in found:
            self.chip, self.addr = "QMC5883P", 0x2C
            self._w(0x29, 0x06)        # axis sign setting
            self._w(0x0B, 0x08)        # set/reset on, 8 gauss range
            self._w(0x0A, 0xCD)        # normal mode, 200 Hz
        elif 0x1E in found:
            self.chip, self.addr = "HMC5883L", 0x1E
            self._w(0x00, 0x78)        # 8 sample average, 75 Hz
            self._w(0x01, 0x20)        # gain 1.3 gauss
            self._w(0x02, 0x00)        # continuous measurement
        else:
            raise OSError("No GY-273 found. Check wiring: SDA->GPIO21, SCL->GPIO22, VCC->3V3, GND->GND")
        print("Magnetometer chip:", self.chip)
        time.sleep_ms(20)

    def _w(self, reg, val):
        self.i2c.writeto_mem(self.addr, reg, bytes([val]))

    def read(self):
        """Return raw (x, y, z)."""
        if self.chip == "QMC5883L":
            return struct.unpack("<hhh", self.i2c.readfrom_mem(self.addr, 0x00, 6))
        if self.chip == "QMC5883P":
            return struct.unpack("<hhh", self.i2c.readfrom_mem(self.addr, 0x01, 6))
        x, z, y = struct.unpack(">hhh", self.i2c.readfrom_mem(self.addr, 0x03, 6))
        return x, y, z


# ---------------------------------------------------------------- settings file
DEFAULTS = {"ox": 0.0, "oy": 0.0, "sx": 1.0, "sy": 1.0, "dec": 0.0, "flip": False, "cal": False}


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE) as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s):
    with open(SETTINGS_FILE, "w") as f:
        json.dump(s, f)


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


class CompassBLE:
    def __init__(self, on_command):
        self.on_command = on_command
        self.conns = set()
        self.ble = bluetooth.BLE()
        self.ble.active(True)
        self.ble.config(gap_name=DEVICE_NAME)
        self.ble.irq(self._irq)
        service = (SERVICE_UUID, (
            (DATA_UUID, _FLAG_READ | _FLAG_NOTIFY),
            (CMD_UUID, _FLAG_WRITE | _FLAG_WRITE_NO_RESPONSE),
        ))
        ((self.h_data, self.h_cmd),) = self.ble.gatts_register_services((service,))
        self.adv = _adv_field(0x01, b"\x06") + _adv_field(0x09, DEVICE_NAME.encode())
        self.resp = _adv_field(0x07, bytes(SERVICE_UUID))
        self.advertise()

    def advertise(self):
        self.ble.gap_advertise(100000, adv_data=self.adv, resp_data=self.resp)
        print("Bluetooth: advertising as", DEVICE_NAME)

    def _irq(self, event, data):
        if event == _IRQ_CENTRAL_CONNECT:
            self.conns.add(data[0])
            print("Bluetooth: phone connected")
        elif event == _IRQ_CENTRAL_DISCONNECT:
            self.conns.discard(data[0])
            print("Bluetooth: phone disconnected")
            self.advertise()
        elif event == _IRQ_GATTS_WRITE:
            conn, handle = data[0], data[1]
            if handle == self.h_cmd:
                text = bytes(self.ble.gatts_read(self.h_cmd)).decode().strip()
                self.on_command(text)

    def send(self, payload):
        self.ble.gatts_write(self.h_data, payload)
        for c in list(self.conns):
            try:
                self.ble.gatts_notify(c, self.h_data)
            except OSError:
                pass


# ---------------------------------------------------------------- optional MPU6050 tilt sensor
class TiltSensor:
    """MPU6050 accelerometer, used to correct the heading when the compass is tilted.
    Mount it so its X and Y arrows point the same way as the GY-273's arrows."""

    def __init__(self, i2c, addr):
        self.i2c, self.addr = i2c, addr
        i2c.writeto_mem(addr, 0x6B, b"\x00")     # wake up
        i2c.writeto_mem(addr, 0x1C, b"\x00")     # accelerometer range +-2 g
        i2c.writeto_mem(addr, 0x1A, b"\x04")     # low-pass filter ~20 Hz
        self.ax, self.ay, self.az = 0.0, 0.0, 1.0
        self.first = True
        print("Tilt sensor: MPU6050 found at", hex(addr))

    def read(self):
        """Return smoothed (ax, ay, az) in g, with the level offsets removed."""
        ax, ay, az = struct.unpack(">hhh", self.i2c.readfrom_mem(self.addr, 0x3B, 6))
        ax = ax / 16384 - settings["lx"]
        ay = ay / 16384 - settings["ly"]
        az = az / 16384 - settings["lz"]
        k = 1.0 if self.first else 0.3
        self.first = False
        self.ax += k * (ax - self.ax)
        self.ay += k * (ay - self.ay)
        self.az += k * (az - self.az)
        return self.ax, self.ay, self.az


def find_tilt_sensor(i2c):
    found = i2c.scan()
    for addr in (0x68, 0x69):
        if addr in found:
            try:
                return TiltSensor(i2c, addr)
            except OSError as e:
                print("MPU6050 found but not responding:", e)
    print("Tilt sensor: none (keep the compass level for accurate readings)")
    return None


# ---------------------------------------------------------------- compass logic
DEFAULTS.update({"oz": 0.0, "sz": 1.0, "lx": 0.0, "ly": 0.0, "lz": 0.0, "level": False})
settings = load_settings()
for _k, _v in DEFAULTS.items():
    settings.setdefault(_k, _v)
pending = []          # commands waiting to be handled in the main loop
cal = None            # magnetometer calibration state while calibrating
level = None          # accelerometer levelling state while levelling


def cmd(text):
    """Queue a command to be handled by the main loop."""
    pending.append(text)


def handle(text):
    global cal, level, settings
    t = text.upper()
    print("Command:", text)
    if t == "CAL":
        cal = {"start": time.ticks_ms(), "min": [32767] * 3, "max": [-32768] * 3}
        print("Calibrating: rotate the board slowly in every direction (up to", CAL_SECONDS, "seconds)")
    elif t == "END":
        finish_calibration()
    elif t == "LEVEL":
        level = {"n": 0, "sum": [0.0, 0.0, 0.0]}
        print("Levelling: keep the compass still on a flat surface")
    elif t.startswith("DEC="):
        try:
            settings["dec"] = float(t[4:])
            save_settings(settings)
            print("Declination set to", settings["dec"])
        except ValueError:
            print("Bad declination value")
    elif t == "FLIP":
        settings["flip"] = not settings["flip"]
        save_settings(settings)
        print("Flip is now", settings["flip"])
    elif t == "RESET":
        settings = dict(DEFAULTS)
        save_settings(settings)
        print("Settings reset")


def finish_calibration():
    global cal
    if cal is None:
        return
    d = [cal["max"][i] - cal["min"][i] for i in range(3)]
    if d[0] < 50 or d[1] < 50:
        print("Calibration failed: not enough movement. Try again and turn the board all the way round.")
    else:
        use_z = d[2] >= 50     # z can only be calibrated if the board was tilted
        avg = (d[0] + d[1] + (d[2] if use_z else 0)) / (3 if use_z else 2)
        settings["ox"] = (cal["max"][0] + cal["min"][0]) / 2
        settings["oy"] = (cal["max"][1] + cal["min"][1]) / 2
        settings["sx"] = avg / d[0]
        settings["sy"] = avg / d[1]
        if use_z:
            settings["oz"] = (cal["max"][2] + cal["min"][2]) / 2
            settings["sz"] = avg / d[2]
        settings["cal"] = True
        save_settings(settings)
        print("Calibration saved:", settings)
    cal = None


def heading_from(x, y, z, accel):
    """Heading in degrees, 0 = north, clockwise. Uses tilt correction when accel is given."""
    mx = (x - settings["ox"]) * settings["sx"]
    my = (y - settings["oy"]) * settings["sy"]
    mz = (z - settings["oz"]) * settings["sz"]
    if accel is None:
        h = math.degrees(math.atan2(my, mx))
    else:
        ux, uy, uz = accel                     # "up" direction as seen by the board
        ex, ey, ez = my * uz - mz * uy, mz * ux - mx * uz, mx * uy - my * ux    # east = m x up
        nx = uy * ez - uz * ey                 # north = up x east (only x part needed)
        h = math.degrees(math.atan2(ex, nx))
    if settings["flip"]:
        h = -h
    return (h + settings["dec"]) % 360


def find_i2c():
    """Use SDA_PIN/SCL_PIN, but also try other common pin pairs in case the wires differ."""
    pairs = [(SDA_PIN, SCL_PIN), (SCL_PIN, SDA_PIN), (21, 22), (22, 21), (23, 19), (19, 23), (4, 5), (5, 4),
             (32, 33), (33, 32), (25, 26), (26, 25), (18, 19), (19, 18), (16, 17), (17, 16)]
    for sda, scl in pairs:
        try:
            i2c = I2C(0, sda=Pin(sda), scl=Pin(scl), freq=100000)
            if any(a in (0x0D, 0x1E, 0x2C) for a in i2c.scan()):
                print("GY-273 found with SDA=GPIO{} SCL=GPIO{}".format(sda, scl))
                return i2c
        except Exception:
            pass
    return I2C(0, sda=Pin(SDA_PIN), scl=Pin(SCL_PIN), freq=100000)


def main():
    global level
    led = Pin(LED_PIN, Pin.OUT)
    button = Pin(BUTTON_PIN, Pin.IN, Pin.PULL_UP)
    i2c = find_i2c()
    mag = Magnetometer(i2c)
    tilt = find_tilt_sensor(i2c)
    ble = CompassBLE(cmd)

    # smoothed heading kept as a unit vector so 359 -> 0 doesn't jump
    sx = sy = None
    button_down_since = None
    last_print = 0
    tick = 0
    pitch = roll = 0.0

    while True:
        while pending:
            handle(pending.pop(0))

        try:
            x, y, z = mag.read()
            accel = tilt.read() if tilt else None
        except OSError as e:
            print("Read error:", e)
            time.sleep_ms(200)
            continue

        if accel is not None:
            ax, ay, az = accel
            roll = math.degrees(math.atan2(ay, az))
            pitch = math.degrees(math.atan2(-ax, math.sqrt(ay * ay + az * az)))

        # levelling the tilt sensor: average 20 readings taken flat
        if level is not None:
            if tilt is None:
                print("No MPU6050 fitted, nothing to level")
                level = None
            else:
                raw = struct.unpack(">hhh", i2c.readfrom_mem(tilt.addr, 0x3B, 6))
                for i in range(3):
                    level["sum"][i] += raw[i] / 16384
                level["n"] += 1
                if level["n"] >= 30:
                    n = level["n"]
                    settings["lx"] = level["sum"][0] / n
                    settings["ly"] = level["sum"][1] / n
                    settings["lz"] = level["sum"][2] / n - 1.0
                    settings["level"] = True
                    save_settings(settings)
                    tilt.first = True
                    print("Level saved")
                    level = None

        if cal is not None:
            for i, v in enumerate((x, y, z)):
                cal["min"][i] = min(cal["min"][i], v)
                cal["max"][i] = max(cal["max"][i], v)
            led.value((tick // 6) % 2)
            if time.ticks_diff(time.ticks_ms(), cal["start"]) > CAL_SECONDS * 1000:
                finish_calibration()
        else:
            led.value(1 if ble.conns else 0)

        h = heading_from(x, y, z, accel)
        r = math.radians(h)
        if sx is None:
            sx, sy = math.cos(r), math.sin(r)
        else:
            sx += SMOOTHING * (math.cos(r) - sx)
            sy += SMOOTHING * (math.sin(r) - sy)
        smooth = math.degrees(math.atan2(sy, sx)) % 360

        # BOOT button held for 1 s -> calibrate
        if button.value() == 0:
            if button_down_since is None:
                button_down_since = time.ticks_ms()
            elif cal is None and time.ticks_diff(time.ticks_ms(), button_down_since) > 1000:
                cmd("CAL")
                button_down_since = time.ticks_ms() + 60000
        else:
            button_down_since = None

        # Data packet (14 bytes, little endian):
        #   uint16 heading*10, int16 x, int16 y, int16 z, int16 declination*10,
        #   uint8 flags, uint8 calibration seconds left, int8 pitch, int8 roll
        #   flags: bit0 calibrating, bit1 calibrated, bit2 flipped, bit3 MPU6050 fitted,
        #          bit4 MPU6050 levelled, bit5 levelling now
        flags = ((1 if cal else 0) | (2 if settings["cal"] else 0) | (4 if settings["flip"] else 0)
                 | (8 if tilt else 0) | (16 if settings["level"] else 0) | (32 if level else 0))
        left = 0
        if cal:
            left = max(0, CAL_SECONDS - time.ticks_diff(time.ticks_ms(), cal["start"]) // 1000)
        clamp = lambda v: max(-127, min(127, int(v)))
        packet = struct.pack("<HhhhhBBbb", int(smooth * 10) % 3600, x, y, z,
                             int(settings["dec"] * 10), flags, left, clamp(pitch), clamp(roll))
        ble.send(packet)

        now = time.ticks_ms()
        if time.ticks_diff(now, last_print) > 500:
            last_print = now
            extra = "  pitch={:.0f} roll={:.0f}".format(pitch, roll) if tilt else ""
            print("Heading: {:5.1f}  raw x={} y={} z={}{}{}".format(
                round(smooth, 1) % 360, x, y, z, extra, "  (calibrating)" if cal else ""))

        tick += 1
        time.sleep_ms(LOOP_MS)


main()
