# Bluetooth "Fitness Machine Service" (FTMS) treadmill, the standard that smart treadmills use.
# Phones, Zwift, Kinomap and the Smart Treadmill web app see this board as a treadmill.
import math
import struct
import bluetooth
from micropython import const

_CONNECT = const(1)
_DISCONNECT = const(2)
_WRITE = const(3)

FTMS = bluetooth.UUID(0x1826)
FEATURE = bluetooth.UUID(0x2ACC)
TREADMILL_DATA = bluetooth.UUID(0x2ACD)
SPEED_RANGE = bluetooth.UUID(0x2AD4)
INCLINE_RANGE = bluetooth.UUID(0x2AD5)
CONTROL_POINT = bluetooth.UUID(0x2AD9)
STATUS = bluetooth.UUID(0x2ADA)
HR_SERVICE = bluetooth.UUID(0x180D)
HR_MEASUREMENT = bluetooth.UUID(0x2A37)

# Treadmill Data flags: speed (always), total distance, inclination + ramp angle, elevation gain,
# elapsed time, and heart rate when a strap is connected
DATA_FLAGS = 0x0004 | 0x0008 | 0x0010 | 0x0400
FLAG_HR = 0x0100

# Control point op codes / results
OP_REQUEST_CONTROL, OP_RESET, OP_SPEED, OP_INCLINE, OP_START, OP_STOP = 0x00, 0x01, 0x02, 0x03, 0x07, 0x08
OK, NOT_SUPPORTED, INVALID_PARAMETER = 0x01, 0x02, 0x03


def treadmill_data(kmh, dist_m, incline, elev_up_m, elev_down_m, elapsed_s, bpm=None):
    """Treadmill Data notification (FTMS 4.9): 17 bytes, 18 with heart rate.
    Field order is fixed by the spec: ... elevation gain, [heart rate], elapsed time."""
    d = int(max(0, dist_m)) & 0xFFFFFF
    ramp = math.degrees(math.atan(incline / 100))
    head = struct.pack("<HHHBhhHH", DATA_FLAGS | (FLAG_HR if bpm else 0), int(kmh * 100 + 0.5),
                       d & 0xFFFF, d >> 16, int(round(incline * 10)), int(round(ramp * 10)),
                       min(0xFFFF, int(elev_up_m * 10)), min(0xFFFF, int(elev_down_m * 10)))
    hr = bytes((min(255, int(bpm)),)) if bpm else b""
    return head + hr + struct.pack("<H", min(0xFFFF, int(elapsed_s)))


def _adv(name):
    adv = bytes((2, 0x01, 0x06))                              # LE general discoverable, no classic BT
    adv += bytes((3, 0x03, 0x26, 0x18))                       # complete list of 16-bit services: FTMS
    adv += bytes((6, 0x16, 0x26, 0x18, 0x01, 0x01, 0x00))     # FTMS service data: available, treadmill
    n = name.encode()[:29]
    resp = bytes((len(n) + 1, 0x09)) + n                      # name goes in the scan response
    return adv, resp


class Ftms:
    """on_control(op, params) -> result code. Pass control=False for a treadmill the board can't drive,
    and incline_control=False when it can set the speed but not the incline.
    Set .central_irq to receive the BLE events of the board's own connections (the HR strap)."""

    def __init__(self, name, control, on_control, cfg, incline_control=True):
        self.on_control = on_control
        self.central_irq = None
        self.conns = set()
        self.ble = bluetooth.BLE()
        self.ble.active(True)
        try:
            self.ble.config(gap_name=name)
        except (OSError, ValueError):
            pass
        self.ble.irq(self._irq)
        R, N, W, I = bluetooth.FLAG_READ, bluetooth.FLAG_NOTIFY, bluetooth.FLAG_WRITE, bluetooth.FLAG_INDICATE
        chars = [(FEATURE, R), (TREADMILL_DATA, N), (SPEED_RANGE, R), (INCLINE_RANGE, R), (STATUS, N)]
        if control:
            chars.append((CONTROL_POINT, W | I))
        # The board is also a standard heart-rate monitor (relaying the strap), for apps like Zwift.
        handles, hr_handles = self.ble.gatts_register_services(
            ((FTMS, tuple(chars)), (HR_SERVICE, ((HR_MEASUREMENT, N),))))
        self.h_feature, self.h_data, self.h_speed, self.h_incline, self.h_status = handles[:5]
        self.h_cp = handles[5] if control else None
        self.h_hr = hr_handles[0]
        # Features: total distance, inclination, elevation gain, heart rate, elapsed time.
        # Target settings (only when we accept control): speed, inclination.
        features = (1 << 2) | (1 << 3) | (1 << 4) | (1 << 10) | (1 << 12)
        targets = (0b01 | (0b10 if incline_control else 0)) if control else 0
        self.ble.gatts_write(self.h_feature, struct.pack("<II", features, targets))
        self.ble.gatts_write(self.h_speed, struct.pack("<HHH", 50, int(cfg.MAX_SPEED_KMH * 100), 10))
        self.ble.gatts_write(self.h_incline, struct.pack("<hhH", int(cfg.MIN_INCLINE * 10),
                                                         int(cfg.MAX_INCLINE * 10), 5))
        self._adv, self._resp = _adv(name)
        self.advertise()

    def advertise(self):
        try:
            self.ble.gap_advertise(250_000, adv_data=self._adv, resp_data=self._resp)
        except OSError:
            pass

    def connected(self):
        return bool(self.conns)

    def send(self, payload):
        for c in tuple(self.conns):
            try:
                self.ble.gatts_notify(c, self.h_data, payload)
            except OSError:
                pass

    def heart_rate(self, bpm):
        """Heart Rate Measurement notification (8-bit value)."""
        for c in tuple(self.conns):
            try:
                self.ble.gatts_notify(c, self.h_hr, bytes((0, min(255, int(bpm)))))
            except OSError:
                pass

    def status(self, payload):
        """Fitness Machine Status notification, e.g. b'\\x05' + speed when the target speed changes."""
        for c in tuple(self.conns):
            try:
                self.ble.gatts_notify(c, self.h_status, payload)
            except OSError:
                pass

    def _irq(self, event, data):
        if event > _WRITE:                      # central-role events: scan results, strap connection...
            if self.central_irq:
                self.central_irq(event, data)
            return
        if event == _CONNECT:
            self.conns.add(data[0])
            if len(self.conns) < 2:
                self.advertise()                 # let a second app (e.g. Zwift) connect too
        elif event == _DISCONNECT:
            self.conns.discard(data[0])
            self.advertise()
        elif event == _WRITE:
            conn, handle = data[0], data[1]
            if handle != self.h_cp:
                return
            msg = self.ble.gatts_read(self.h_cp)
            if not msg:
                return
            op = msg[0]
            try:
                result = self.on_control(op, bytes(msg[1:]))
            except Exception as e:               # never let a bad command kill the radio
                print("control error:", e)
                result = INVALID_PARAMETER
            try:
                self.ble.gatts_indicate(conn, self.h_cp, bytes((0x80, op, result)))
            except OSError:
                pass
