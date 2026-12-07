# Home Gym: treadmill (and rower) app

One phone app for the gym machines. Pick **Treadmill** or **Rower** at the top, connect the machine and your Bluetooth heart strap, tap **Start**. When you tap **Finish** the session is saved on the phone and sent to Intervals.icu.

- `index.html`: the phone app, live at https://russellwheeler.github.io/test.github.io/gym/
- `esp32-treadmill/main.py` ([download](https://raw.githubusercontent.com/Russellwheeler/test.github.io/main/gym/esp32-treadmill/main.py)): the program for the ESP32-C3 on the treadmill (MicroPython)

It runs in Chrome on Android. On iPhone use the free **Bluefy** browser (Safari has no Bluetooth for web pages). Chrome menu > **Add to Home screen** makes it open like a normal app.

Want to look round without any hardware? Open https://russellwheeler.github.io/test.github.io/gym/?demo

## What it records

| Treadmill | Rower |
|---|---|
| Time, distance, speed, pace, average pace | Time, distance, pace /500m, average pace |
| Incline %, metres climbed | Stroke rate, strokes, power |
| Heart rate with zone (Z1 to Z5) | Heart rate with zone |

There's a live graph of heart rate (red), speed (blue) and incline (grey). The screen stays on while recording. It auto-pauses when the belt stops (you can turn that off in Settings). If the phone or browser closes mid-session, the session is recovered next time you open the app.

Sessions are uploaded as a FIT file, so Intervals.icu gets every second of speed, distance, heart rate and incline (as grade and altitude), marked as **Run > Treadmill** or **Rowing > Indoor rowing**.

## 1. Parts for the treadmill

- ESP32-C3 board (e.g. ESP32-C3 SuperMini)
- **NJK-5002C Hall sensor** (NPN, normally open, 5-30 V) with the round magnet that comes with it
- MPU6050 (GY-521) board for the incline
- A **Schottky diode** (1N5819, BAT85, BAT43 or similar) and a **10 kΩ resistor**
- A USB power supply, a few wires, and strong glue (epoxy) for the magnet

## 2. Wiring

| From | To ESP32-C3 |
|---|---|
| Sensor brown (+) | 5V |
| Sensor blue (−) | GND |
| Sensor black (signal) | Schottky diode, **striped end to the black wire**, other end to GPIO3 |
| 10 kΩ resistor | between GPIO3 and 3V3 |
| MPU6050 VCC | 3V3 |
| MPU6050 GND | GND |
| MPU6050 SDA | GPIO5 |
| MPU6050 SCL | GPIO6 |

Why the diode: many NJK-5002Cs have a pull-up resistor inside that holds the black wire at the supply voltage (5 V) when no magnet is near, and the C3's pins only take 3.3 V. The diode lets the sensor pull GPIO3 down to GND when the magnet passes but never lets 5 V through; the 10 kΩ resistor pulls GPIO3 up to 3.3 V the rest of the time. Use a Schottky type: an ordinary 1N4148/1N4001 drops too much voltage for the C3 to see a clean "low".

No diode to hand? Check first: power the sensor from 5 V, keep the magnet away and measure black-to-GND with a multimeter. If it reads about 0 V (no internal pull-up), you can wire black straight to GPIO3 with the 10 kΩ resistor. If it reads about 5 V, you need the diode.

## 3. Mounting

**Speed sensor:** glue the magnet to the flat side of the front roller's pulley (under the motor cover), near its outer edge. Clean it first and use epoxy; it spins fast. Mount the sensor on one of its brackets so its blue tip points at the pulley and the magnet passes 3-8 mm in front of it once per turn. Turn the belt slowly by hand: the sensor's red LED should light each time the magnet goes past. If it never lights, the magnet is the wrong way round (these sensors only react to one pole), so turn it over. Keep the wires clear of the drive belt and flywheel. Use **one** magnet (or set "Magnets on roller" in the app if you fit more).

**Incline sensor:** screw the MPU6050 flat to the treadmill **frame that tilts with the deck** (not the uprights or the floor base), with the **X arrow pointing to the front** of the treadmill. Inside the motor cover is a good spot. Keep it away from the motor if you can; it only measures tilt, so the motor's magnetism doesn't matter, but vibration does, so fix it firmly.

Shield the ESP32 from the motor controller board where you can; a box or a short distance away is enough.

## 4. Put MicroPython on the ESP32-C3 (once)

1. `pip install esptool mpremote`
2. Download the ESP32-C3 firmware `.bin` from https://micropython.org/download/ESP32_GENERIC_C3/
3. Plug in the board and find its COM port (Device Manager > Ports). The C3 uses its own USB, so it shows as "USB Serial Device (COMx)".
4. Flash it (note the C3 starts at address **0**, not 0x1000 like the ESP32 compass):
   ```
   python -m esptool --chip esp32c3 --port COM5 erase_flash
   python -m esptool --chip esp32c3 --port COM5 --baud 460800 write_flash 0 ESP32_GENERIC_C3-xxxxxxxx.bin
   ```
   If it won't connect, hold **BOOT**, tap **RESET**, release BOOT, and try again.

## 5. Copy the treadmill program

```
python -m mpremote connect COM5 cp main.py :main.py
python -m mpremote connect COM5 reset
python -m mpremote connect COM5 repl
```

You should see something like:

```
MPU6050 found with SDA=GPIO5 SCL=GPIO6
Incline sensor: MPU6050 found at 0x68
Bluetooth: advertising as Treadmill-C3
Speed  9.98 km/h  incline   2.0%  distance   153.2 m  pulses 976  (17.66/s)
```

Ctrl+] leaves the REPL.

### The board's LED

| Colour | Means |
|---|---|
| Short blue blink every 2 s | Running, waiting for the phone to connect |
| Green | Connected to the phone |
| Amber | Connected, but no incline sensor (MPU6050) was found: check its wiring |
| Cyan flicker | A pulse from the belt sensor (each time the magnet passes): turn the belt by hand to test |

This is for the colour LED on the **ESP32-C3 SuperMini Plus**. If your board is the basic SuperMini with a plain blue LED, set `LED_RGB = False` near the top of `main.py`: the LED is then on when connected and flickers with belt pulses. If the colours look swapped (e.g. red instead of green), your board's LED uses a different colour order; tell me and I'll swap it, or turn the brightness down with `LED_BRIGHTNESS`.

## 6. Calibrate (once)

In the app, choose **Treadmill**, connect to **Treadmill-C3**, then open **Treadmill setup and calibration**:

1. **Speed:** set the treadmill to a steady speed you use a lot (e.g. 10 km/h), walk or run on it, type that speed in and tap **Calibrate speed**. (Or, under "by hand", enter the roller diameter and the number of magnets and tap Save.)
2. **Incline:** set the treadmill to 0% and tap **Set level (0%)**. Raise it: if it reads negative, tap **Reverse incline**.

Settings are saved on the ESP32.

## 7. Intervals.icu

1. On intervals.icu go to **Settings > Developer Settings** and copy your **API key**.
2. In the app open **Settings and Intervals.icu**, paste the key, leave Athlete ID as 0, tap **Test connection**.
3. Set your max heart rate (for the zones) and weight (for the calorie estimate).

With "Upload automatically" ticked, each session goes up as soon as you tap Finish. With no internet it stays on the phone marked "Not uploaded": tap **Upload** later, or **FIT** to download the file and upload it on the Intervals.icu website.

## Rower

The Rower option connects to any rower that sends standard Bluetooth FTMS rower data (most modern rowers and most ESP32 WaterRower add-ons do). If your rower's ESP32 uses its own format instead, its data needs adding to the app.

## Other apps

The ESP32 shows up as a standard Bluetooth FTMS treadmill, so Zwift, Kinomap and similar apps can also read speed and incline from it.

## Troubleshooting

- **Speed reads 0:** turn the belt by hand and watch the sensor's red LED. Not lighting: move it closer to the magnet or turn the magnet over. LED lights but the REPL shows no pulses: check the diode is the right way round (stripe to the black wire) and the 10 kΩ resistor goes to 3V3.
- **Speed jumps around or reads double:** the magnet is on the edge of range, or the pulley's steel catches the field twice. Move the sensor a little closer and recalibrate.
- **Incline drifts while running:** fix the MPU6050 more firmly; it is smoothed over about a second so it reacts calmly to changes.
- **Upload says the key wasn't accepted:** paste it again (no spaces) and keep Athlete ID at 0.
