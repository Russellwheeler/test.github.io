# XPT2046 resistive touch controller on the CYD's own pins (separate from the display bus).
import json
from machine import Pin, SoftSPI

CAL_FILE = "touch.json"


class Touch:
    def __init__(self):
        self.spi = SoftSPI(baudrate=1_000_000, polarity=0, phase=0,
                           sck=Pin(25), mosi=Pin(32), miso=Pin(39))
        self.cs = Pin(33, Pin.OUT, value=1)
        self.irq = Pin(36, Pin.IN)             # low while touched
        # raw -> screen mapping: (swap, ax, bx, ay, by) with x = ax*raw + bx
        self.cal = None
        try:
            with open(CAL_FILE) as f:
                self.cal = json.load(f)
        except (OSError, ValueError):
            pass

    def _read(self, cmd):
        buf = bytearray(2)
        self.cs(0)
        self.spi.write(bytes([cmd]))
        self.spi.readinto(buf)
        self.cs(1)
        return ((buf[0] << 8) | buf[1]) >> 3

    def raw(self):
        """Median of 5 readings, or None if not touched."""
        if self.irq():
            return None
        xs, ys = [], []
        for _ in range(5):
            xs.append(self._read(0xD0))
            ys.append(self._read(0x90))
        if self.irq():                        # lifted during the read
            return None
        xs.sort()
        ys.sort()
        if xs[2] < 50 or ys[2] < 50:
            return None
        return xs[2], ys[2]

    def get(self):
        """Screen (x, y) or None."""
        r = self.raw()
        if r is None:
            return None
        if not self.cal:                      # typical CYD values until calibrated
            rx, ry = r
            return int((rx - 300) * 320 / 3600), int((ry - 200) * 240 / 3500)
        swap, ax, bx, ay, by = self.cal
        rx, ry = (r[1], r[0]) if swap else r
        return int(ax * rx + bx), int(ay * ry + by)

    def calibrate(self, points):
        """points: [((sx, sy), (rx, ry)), ...] for top-left, top-right, bottom-left targets."""
        (s0, r0), (s1, r1), (s2, r2) = points
        # Whichever raw axis changed most between the two top targets is the screen x axis.
        swap = abs(r1[1] - r0[1]) > abs(r1[0] - r0[0])
        f = (lambda r: (r[1], r[0])) if swap else (lambda r: r)
        r0, r1, r2 = f(r0), f(r1), f(r2)
        ax = (s1[0] - s0[0]) / (r1[0] - r0[0])
        bx = s0[0] - ax * r0[0]
        ay = (s2[1] - s0[1]) / (r2[1] - r0[1])
        by = s0[1] - ay * r0[1]
        self.cal = [swap, ax, bx, ay, by]
        with open(CAL_FILE, "w") as fh:
            json.dump(self.cal, fh)
