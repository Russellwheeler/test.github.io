# Minimal ILI9341 / ST7789 driver for the CYD (320x240 landscape, RGB565) plus drawing helpers:
# filled rectangles, 8x8 text scaled up, and seven-segment digits for the big numbers.
import time
import framebuf
from machine import Pin, SPI
import config

W, H = 320, 240


def rgb(r, g, b):
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


class Display:
    def __init__(self):
        self.spi = SPI(1, baudrate=40_000_000, sck=Pin(14), mosi=Pin(13), miso=Pin(12))
        self.cs = Pin(15, Pin.OUT, value=1)
        self.dc = Pin(2, Pin.OUT, value=0)
        self.bl = Pin(21, Pin.OUT, value=0)
        self._buf = bytearray(1024)
        self._init_panel()
        self.bl(1)

    # -- low level
    def _cmd(self, c, data=None):
        self.cs(0)
        self.dc(0)
        self.spi.write(bytes([c]))
        if data:
            self.dc(1)
            self.spi.write(bytes(data))
        self.cs(1)

    def _init_panel(self):
        self._cmd(0x01)                        # software reset
        time.sleep_ms(150)
        if config.DISPLAY == "ST7789":
            seq = ((0x11, None, 120), (0x3A, (0x55,), 0), (0x36, (config.MADCTL,), 0),
                   (0x21, None, 0), (0x13, None, 0), (0x29, None, 50))
        else:
            seq = ((0xCF, (0x00, 0xC1, 0x30), 0), (0xED, (0x64, 0x03, 0x12, 0x81), 0),
                   (0xE8, (0x85, 0x00, 0x78), 0), (0xCB, (0x39, 0x2C, 0x00, 0x34, 0x02), 0),
                   (0xF7, (0x20,), 0), (0xEA, (0x00, 0x00), 0), (0xC0, (0x23,), 0), (0xC1, (0x10,), 0),
                   (0xC5, (0x3E, 0x28), 0), (0xC7, (0x86,), 0), (0x36, (config.MADCTL,), 0),
                   (0x3A, (0x55,), 0), (0xB1, (0x00, 0x18), 0), (0xB6, (0x08, 0x82, 0x27), 0),
                   (0xF2, (0x00,), 0), (0x26, (0x01,), 0),
                   (0xE0, (0x0F, 0x31, 0x2B, 0x0C, 0x0E, 0x08, 0x4E, 0xF1, 0x37, 0x07, 0x10, 0x03, 0x0E,
                           0x09, 0x00), 0),
                   (0xE1, (0x00, 0x0E, 0x14, 0x03, 0x11, 0x07, 0x31, 0xC1, 0x48, 0x08, 0x0F, 0x0C, 0x31,
                           0x36, 0x0F), 0),
                   (0x11, None, 120), (0x29, None, 50))
        for c, d, ms in seq:
            self._cmd(c, d)
            if ms:
                time.sleep_ms(ms)

    def _window(self, x, y, w, h):
        self._cmd(0x2A, (x >> 8, x & 0xFF, (x + w - 1) >> 8, (x + w - 1) & 0xFF))
        self._cmd(0x2B, (y >> 8, y & 0xFF, (y + h - 1) >> 8, (y + h - 1) & 0xFF))
        self.cs(0)
        self.dc(0)
        self.spi.write(b"\x2c")
        self.dc(1)                             # caller writes pixels, then cs(1)

    # -- drawing
    def fill_rect(self, x, y, w, h, c):
        if w <= 0 or h <= 0:
            return
        if x < 0:
            w += x
            x = 0
        if y < 0:
            h += y
            y = 0
        w = min(w, W - x)
        h = min(h, H - y)
        if w <= 0 or h <= 0:
            return
        hi, lo = c >> 8, c & 0xFF
        buf = self._buf
        for i in range(0, len(buf), 2):
            buf[i] = hi
            buf[i + 1] = lo
        n = w * h * 2
        self._window(x, y, w, h)
        mv = memoryview(buf)
        while n > 0:
            k = min(n, len(buf))
            self.spi.write(mv[:k])
            n -= k
        self.cs(1)

    def fill(self, c):
        self.fill_rect(0, 0, W, H, c)

    def text(self, s, x, y, fg, bg, scale=1):
        """8x8 font, scaled. Returns the width drawn."""
        n = len(s)
        if not n:
            return 0
        fw = n * 8
        mono = bytearray(((fw + 7) // 8) * 8)
        fb = framebuf.FrameBuffer(mono, fw, 8, framebuf.MONO_HLSB)
        fb.text(s, 0, 0, 1)
        w = fw * scale
        if x + w > W:                            # clip to the screen
            fw = (W - x) // scale
            w = fw * scale
        row = bytearray(w * 2)
        fh, fl, bh, bl = fg >> 8, fg & 0xFF, bg >> 8, bg & 0xFF
        self._window(x, y, w, 8 * scale)
        for r in range(8):
            i = 0
            for c in range(fw):
                if fb.pixel(c, r):
                    a, b = fh, fl
                else:
                    a, b = bh, bl
                for _ in range(scale):
                    row[i] = a
                    row[i + 1] = b
                    i += 2
            for _ in range(scale):
                self.spi.write(row)
        self.cs(1)
        return w

    @staticmethod
    def text_width(s, scale=1):
        return len(s) * 8 * scale

    # -- seven-segment numbers
    #  segments: a top, b top-right, c bottom-right, d bottom, e bottom-left, f top-left, g middle
    _SEG = {"0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd",
            "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcfgd", "-": "g", " ": ""}

    def seg_width(self, s, dw, t):
        return sum((t + t // 2 + 2) if ch == "." else dw + t for ch in s)

    def seg_text(self, s, x, y, dw, dh, t, fg, bg):
        """Draws digits dw wide, dh tall, segment thickness t. Returns the width drawn."""
        x0 = x
        h2 = dh // 2
        for ch in s:
            if ch == ".":
                self.fill_rect(x, y + dh - t, t, t, fg)
                x += t + t // 2 + 2
                continue
            on = self._SEG.get(ch, "")
            self.fill_rect(x, y, dw, dh, bg)
            if "a" in on: self.fill_rect(x + t, y, dw - 2 * t, t, fg)
            if "g" in on: self.fill_rect(x + t, y + h2 - t // 2, dw - 2 * t, t, fg)
            if "d" in on: self.fill_rect(x + t, y + dh - t, dw - 2 * t, t, fg)
            if "f" in on: self.fill_rect(x, y + t, t, h2 - t, fg)
            if "b" in on: self.fill_rect(x + dw - t, y + t, t, h2 - t, fg)
            if "e" in on: self.fill_rect(x, y + h2, t, h2 - t, fg)
            if "c" in on: self.fill_rect(x + dw - t, y + h2, t, h2 - t, fg)
            x += dw + t
        return x - x0
