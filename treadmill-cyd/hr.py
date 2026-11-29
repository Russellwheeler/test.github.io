# Bluetooth heart-rate strap (standard Heart Rate service 0x180D) using MicroPython's
# built-in `bluetooth` module. Pairs with the first strap it finds and then only that one.
import time
import bluetooth
from binascii import hexlify
from micropython import const

_SCAN_RESULT = const(5)
_SCAN_DONE = const(6)
_CONNECT = const(7)
_DISCONNECT = const(8)
_SERVICE_RESULT = const(9)
_SERVICE_DONE = const(10)
_CHAR_RESULT = const(11)
_CHAR_DONE = const(12)
_NOTIFY = const(18)

HR_SERVICE = bluetooth.UUID(0x180D)
HR_MEASUREMENT = bluetooth.UUID(0x2A37)


def _adv_fields(data, kind):
    i, out = 0, []
    while i + 1 < len(data):
        n = data[i]
        if n == 0:
            break
        if data[i + 1] == kind:
            out.append(bytes(data[i + 2:i + 1 + n]))
        i += 1 + n
    return out


def _has_hr_service(adv):
    for kind in (0x02, 0x03):                  # incomplete / complete lists of 16-bit UUIDs
        for f in _adv_fields(adv, kind):
            for j in range(0, len(f) - 1, 2):
                if f[j] == 0x0D and f[j + 1] == 0x18:
                    return True
    return False


class HeartRate:
    def __init__(self, settings, save):
        self.settings = settings
        self.save = save                       # callback to persist settings
        self.bpm = 0
        self.at = 0                            # ticks_ms of the last reading
        self.name = ""
        self.conn = None
        self.state = "off"                     # off / scanning / connecting / connected
        self.next_scan = 0
        self._found = None
        self._range = None
        self._value_handle = None
        self.ble = None
        self.resume()

    # -- lifecycle (BLE is switched off during WiFi uploads to free memory)
    def resume(self):
        self.ble = bluetooth.BLE()
        self.ble.active(True)
        self.ble.irq(self._irq)
        self.state = "idle"
        self.next_scan = time.ticks_ms()

    def suspend(self):
        try:
            if self.conn is not None:
                self.ble.gap_disconnect(self.conn)
            self.ble.active(False)
        except OSError:
            pass
        self.conn = None
        self.state = "off"

    def forget(self):
        self.settings.pop("hr_addr", None)
        self.save()
        if self.conn is not None:
            self.ble.gap_disconnect(self.conn)

    # -- call from the main loop
    def poll(self):
        if self.state == "idle" and time.ticks_diff(time.ticks_ms(), self.next_scan) >= 0:
            self._found = None
            self.state = "scanning"
            self.ble.gap_scan(5000, 30000, 30000, True)

    def fresh(self):
        return self.state == "connected" and time.ticks_diff(time.ticks_ms(), self.at) < 5000

    def status(self):
        if self.state == "connected":
            return self.name or "HR strap"
        if self.state == "off":
            return "off"
        return "looking for your strap" if self.settings.get("hr_addr") else "looking for a strap"

    # -- BLE events
    def _retry(self, delay_ms=3000):
        self.conn = None
        self.state = "idle"
        self.next_scan = time.ticks_add(time.ticks_ms(), delay_ms)

    def _irq(self, event, data):
        if event == _SCAN_RESULT:
            addr_type, addr, _, _, adv = data
            if self._found or not _has_hr_service(adv):
                return
            mac = hexlify(bytes(addr)).decode()
            saved = self.settings.get("hr_addr")
            if saved and saved != mac:
                return                         # someone else's strap
            names = _adv_fields(adv, 0x09) or _adv_fields(adv, 0x08)
            self._found = (addr_type, bytes(addr), names[0].decode("utf-8", "ignore") if names else "HR strap")
            self.ble.gap_scan(None)            # stop scanning; _SCAN_DONE follows
        elif event == _SCAN_DONE:
            if self._found:
                addr_type, addr, name = self._found
                self.name = name
                self.state = "connecting"
                try:
                    self.ble.gap_connect(addr_type, addr)
                except OSError:
                    self._retry()
            else:
                self._retry()
        elif event == _CONNECT:
            self.conn = data[0]
            self._range = None
            self._value_handle = None
            self.ble.gattc_discover_services(self.conn)
        elif event == _SERVICE_RESULT:
            _, start, end, uuid = data
            if uuid == HR_SERVICE:
                self._range = (start, end)
        elif event == _SERVICE_DONE:
            if self._range:
                self.ble.gattc_discover_characteristics(self.conn, *self._range)
            else:
                self.ble.gap_disconnect(self.conn)
        elif event == _CHAR_RESULT:
            _, _, value_handle, _, uuid = data
            if uuid == HR_MEASUREMENT:
                self._value_handle = value_handle
        elif event == _CHAR_DONE:
            if self._value_handle is None:
                self.ble.gap_disconnect(self.conn)
                return
            # Turn on notifications (the CCCD sits right after the value handle on HR straps).
            self.ble.gattc_write(self.conn, self._value_handle + 1, b"\x01\x00", 1)
            self.state = "connected"
            if not self.settings.get("hr_addr"):
                self.settings["hr_addr"] = hexlify(self._found[1]).decode()
                self.save()
        elif event == _NOTIFY:
            _, handle, d = data
            if handle == self._value_handle and len(d) >= 2:
                v = d[1] | (d[2] << 8) if (d[0] & 1) and len(d) >= 3 else d[1]
                if 0 < v < 250:
                    self.bpm = v
                    self.at = time.ticks_ms()
        elif event == _DISCONNECT:
            if self.state != "off":
                self._retry()
