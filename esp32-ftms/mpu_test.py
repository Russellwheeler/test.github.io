# MPU-6050 wiring and orientation test. Doesn't need the rest of the program.
# Run it from Thonny (open this file, press Run) or with:  mpremote run mpu_test.py
# Press Ctrl-C (Thonny: Stop) to finish.
#
# It checks the sensor answers, then prints the tilt along both axes twice a second.
# Tilt the sensor (or the treadmill deck) "uphill": the axis whose number climbs is the one running
# along the belt. Set INCLINE_AXIS in config.py to it, and INCLINE_FLIP = True if it goes negative.
import math
import struct
import time
from machine import I2C, Pin

try:
    import config
    SDA, SCL, ADDR = config.I2C_SDA, config.I2C_SCL, config.MPU_ADDR
except (ImportError, AttributeError):
    SDA, SCL, ADDR = 21, 22, 0x68

CHIPS = {0x68: "MPU-6050", 0x70: "MPU-6500", 0x71: "MPU-9250", 0x73: "MPU-9255", 0x98: "MPU-6050 clone"}

i2c = I2C(0, scl=Pin(SCL), sda=Pin(SDA), freq=100_000)
found = i2c.scan()
print("I2C on SDA=%d SCL=%d found:" % (SDA, SCL), [hex(a) for a in found] or "nothing")
if not found:
    print("Nothing answered. Check: VCC to 3V3, GND to GND, SDA to D%d, SCL to D%d," % (SDA, SCL))
    print("and that SDA/SCL aren't swapped. The module's power LED should be on.")
    raise SystemExit
if ADDR not in found:
    print("Nothing at 0x%02x. If the sensor is at 0x69, set MPU_ADDR = 0x69 in config.py." % ADDR)
    raise SystemExit

i2c.writeto_mem(ADDR, 0x6B, b"\x00")          # wake up
time.sleep_ms(100)
who = i2c.readfrom_mem(ADDR, 0x75, 1)[0]
print("chip:", CHIPS.get(who, "unknown (WHO_AM_I 0x%02x) - may still work" % who))
i2c.writeto_mem(ADDR, 0x1A, b"\x06")          # low-pass filter ~5 Hz
i2c.writeto_mem(ADDR, 0x1C, b"\x00")          # +-2 g


def read():
    x, y, z = struct.unpack(">hhh", i2c.readfrom_mem(ADDR, 0x3B, 6))
    t = struct.unpack(">h", i2c.readfrom_mem(ADDR, 0x41, 2))[0]
    return x / 16384, y / 16384, z / 16384, t / 340 + 36.53


def pct(along, side, up):
    return math.tan(math.atan2(along, math.sqrt(side * side + up * up))) * 100


print()
print("Lay it flat, then tilt it. X% and Y% are the incline if that axis runs along the belt.")
print("  total g should be about 1.00. 'shake' is how much the reading jumps (lower is better).")
print()
n = 0
while True:
    xs = []
    for _ in range(25):                         # 25 readings over half a second
        xs.append(read())
        time.sleep_ms(20)
    x = sum(r[0] for r in xs) / 25
    y = sum(r[1] for r in xs) / 25
    z = sum(r[2] for r in xs) / 25
    shake = max(abs(r[0] - x) + abs(r[1] - y) for r in xs)
    g = math.sqrt(x * x + y * y + z * z)
    if n % 20 == 0:
        print("   X %     Y %   total g  shake   temp")
    n += 1
    print("%6.1f  %6.1f    %5.2f   %5.3f  %4.1fC" % (pct(x, y, z), pct(y, x, z), g, shake, xs[-1][3]))
    if g < 0.8 or g > 1.2:
        print("  ^ total g is off: the sensor may be faulty or the module isn't an MPU-6050")
