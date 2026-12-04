# ESP32 treadmill bridge (MicroPython)

Makes a plain treadmill look like a **Bluetooth smart treadmill** (the standard FTMS protocol).
An ESP32 DevKit reads the belt speed and incline, connects to your **heart-rate strap**, and broadcasts
all three. Your phone connects to just the ESP32 with the [Smart Treadmill web app](../treadmill/),
which records the run and uploads it to intervals.icu as a FIT file. Other apps that support FTMS
treadmills (Zwift, Kinomap…) can connect too, and they also see the ESP32 as a heart-rate monitor.

**No sensors yet?** `SIMULATE = True` (the default) turns the board into an emulated treadmill:
- The web app's **Faster/Slower**, **Incline**, quick-speed buttons, **workouts** and **HR target**
  mode all drive it, just as they would a real smart treadmill.
- Pressing the board's **BOOT** button runs a built-in 15-minute workout. The phone follows each speed
  change the way it follows changes made on a treadmill's console.

## Testing the MPU-6050 before the speed sensor
With `SIMULATE = True` and `REAL_INCLINE = True` (the defaults), the speed is emulated but the
**incline comes from the real MPU-6050**. Wire just the MPU-6050 (see *Wiring* below) and:

1. **Check the wiring:** open `mpu_test.py` in Thonny and press **Run** (or `mpremote run mpu_test.py`).
   It should say `chip: MPU-6050` and print the tilt twice a second. Lay it flat, then tilt one end up:
   the column (X % or Y %) that climbs is the axis that should point along the belt. Press Stop when done.
   - *found: nothing* → check VCC to 3V3, GND, SDA to D21, SCL to D22 (not swapped).
   - *found: ['0x69']* → set `MPU_ADDR = 0x69` in `config.py`.
2. In `config.py`, set `INCLINE_AXIS` (0 = X, 1 = Y) to match.
3. Copy the files to the board and restart (see *Install*), then connect the web app.
   Start a speed from the app (or press BOOT for the built-in workout) and **tilt the sensor by hand**:
   the app's incline follows it, smoothed over about 2 seconds.
4. **Zero it:** lay the sensor level (or set the treadmill to 0 %), **hold BOOT for 3 s** until the LED
   flashes once, and let go. Saved in `settings.json`. If uphill shows as negative, set `INCLINE_FLIP = True`.

In this mode the app can set the speed but not the incline (the board tells it so), and the built-in
workout's incline steps are ignored. No sensor found? It falls back to the emulated incline and says so
in `mpremote repl` / Thonny's shell.

## Install
1. Flash **MicroPython 1.23 or newer** (the *ESP32_GENERIC* build) from
   [micropython.org/download/ESP32_GENERIC](https://micropython.org/download/ESP32_GENERIC/):
   ```
   pip install esptool mpremote
   esptool.py --chip esp32 erase_flash
   esptool.py --chip esp32 write_flash -z 0x1000 ESP32_GENERIC-<version>.bin
   ```
   (Your board has a CH340 USB chip. If the computer doesn't see it, install the CH340 driver.)
2. Check `config.py`, then copy the files and restart:
   ```
   mpremote cp main.py ftms.py hr.py sensors.py config.py :
   mpremote reset
   ```
   `mpremote repl` shows its messages. Press Ctrl-C to stop it.
3. On your Android phone, open the web app in **Chrome**, tap **Connect treadmill** and pick
   **ESP32 Treadmill**. Add your intervals.icu athlete id and API key under *Settings & export*.

## Heart-rate strap
With `HR_STRAP = True` (the default), the board looks for a standard Bluetooth heart-rate strap
(Polar, Garmin, Wahoo, Coospo…), connects to the first one it finds and remembers it, so it ignores
other people's straps. Heart rate is added to the treadmill data each second, and the web app uses it
for the display, the FIT file and HR-target mode. No separate pairing is needed on the phone.

- **Pair a different strap:** hold BOOT for **8 s** (5 flashes). It pairs with the next strap it finds.
- **Strap disconnects mid-run:** the board keeps looking and reconnects when the strap comes back.
- **Some cheap straps allow only one Bluetooth connection.** If the ESP32 has it, the phone can't
  connect to it directly. That's fine, because the phone gets heart rate through the ESP32.
  Don't also tap *+ HR strap* in the app.

## Blue LED
| LED | Meaning |
|---|---|
| short flash every 2 s | waiting for a phone |
| on | phone connected |
| fast flashing | calibrating speed |
| 1 flash while holding BOOT | 3 s reached: let go to zero the incline (MPU test mode) |
| 3 quick flashes | setting saved |
| 5 quick flashes | heart-rate strap forgotten |

## Wiring the real sensors (set `SIMULATE = False`)
| From | To ESP32 DevKit |
|---|---|
| Speed sensor (reed switch) | **D27** and **GND**. No resistor needed: the internal pull-up is used. |
| MPU-6050 / MPU-6500 VCC, GND | **3V3**, **GND** |
| MPU SDA, SCL | **D21**, **D22** |

The pins are set in `config.py` if you'd rather use others. GPIO 34–39 (VP, VN, D34, D35) are input-only
and have no pull-up, so a reed switch on those needs a 10 kΩ resistor to 3V3.
Mounting tips: see [the CYD version's notes](../treadmill-cyd/README.md#mounting).

### Calibrating with the BOOT button
- **Incline zero:** set the treadmill to 0 % and **press** BOOT. If uphill reads negative, set `INCLINE_FLIP = True`.
- **Speed:** run the belt at 10 km/h (`CAL_SPEED_KMH`) on the console, **hold** BOOT for 3 s,
  and keep it steady for 20 s while the LED flashes fast.

Both are saved in `settings.json` on the board.

`mpu_test.py` is a wiring check only; the board doesn't need it copied over.

## What it sends
- **Treadmill Data**, once a second: speed, total distance, incline and ramp angle, elevation gain,
  heart rate (when the strap is connected), and the time spent moving.
- **Heart Rate service:** relays the strap, for apps that want a separate heart-rate monitor.
- **Feature, speed-range and incline-range characteristics**, read by apps when they connect.
- **Control point:** only in emulation mode. A real plain treadmill can't be driven by the board,
  so the web app switches to read-only and you change speed on the console.

`tools/` in the web app folder has the desktop tests for the FIT file.
