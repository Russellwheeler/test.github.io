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

# Treadmill Data flags: speed (always), total distance, inclination + ramp angle, elevation gain, elapsed time
DATA_FLAGS = 0x0004 | 0x0008 | 0x0010 | 0x0400

# Control point op codes / results
OP_REQUEST_CONTROL, OP_RESET, OP_SPEED, OP_INCLINE, OP_START, OP_STOP = 0x00, 0x01, 0x02, 0x03, 0x07, 0x08
OK, NOT_SUPPORTED, INVALID_PARAMETER = 0x01, 0x02, 0x03


def treadmill_data(kmh, dist_m, incline, elev_up_m, elev_down_m, elapsed_s):
    """Treadmill Data notification (FTMS 4.9), 17 bytes."""
    d = int(max(0, dist_m)) & 0xFFFFFF
    ramp = math.degrees(math.atan(incline / 100))
    return struct.pack("<HHHBhhHHH", DATA_FLAGS, int(kmh * 100 + 0.5), d & 0xFFFF, d >> 16,
                       int(round(incline * 10)), int(round(ramp * 10)),
                       min(0xFFFF, int(elev_up_m * 10)), min(0xFFFF, int(elev_down_m * 10)),
                       min(0xFFFF, int(elapsed_s)))


def _adv(name):
    adv = bytes((2, 0x01, 0x06))                              # LE general discoverable, no classic BT
    adv += bytes((3, 0x03, 0x26, 0x18))                       # complete list of 16-bit services: FTMS
    adv += bytes((6, 0x16, 0x26, 0x18, 0x01, 0x01, 0x00))     # FTMS service data: available, treadmill
    n = name.encode()[:29]
    resp = bytes((len(n) + 1, 0x09)) + n                      # name goes in the scan response
    return adv, resp


class Ftms:
    """on_control(op, params) -> result code. Pass control=False for a treadmill the board can't drive."""

    def __init__(self, name, control, on_control, cfg):
        self.on_control = on_control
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
        handles = self.ble.gatts_register_services(((FTMS, tuple(chars)),))[0]
        self.h_feature, self.h_data, self.h_speed, self.h_incline, self.h_status = handles[:5]
        self.h_cp = handles[5] if control else None
        # Features: total distance, inclination, elevation gain, elapsed time.
        # Target settings (only when we accept control): speed, inclination.
        features = (1 << 2) | (1 << 3) | (1 << 4) | (1 << 12)
        targets = 0b11 if control else 0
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

    def status(self, payload):
        """Fitness Machine Status notification, e.g. b'\\x05' + speed when the target speed changes."""
        for c in tuple(self.conns):
            try:
                self.ble.gatts_notify(c, self.h_status, payload)
            except OSError:
                pass

    def _irq(self, event, data):
        if event == _CONNECT:
            self.conns.add(data[0])
            if len(self.conns) < 3:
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
