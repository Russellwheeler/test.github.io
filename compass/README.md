# ESP32 Bluetooth Digital Compass

An ESP32 reads a GY-273 compass module and sends the heading over Bluetooth to a phone web app.

Files:

- `esp32/main.py` ([download](https://raw.githubusercontent.com/Russellwheeler/test.github.io/main/compass/esp32/main.py)) is the program for the ESP32 (MicroPython).
- `index.html` is the phone app, live at https://russellwheeler.github.io/test.github.io/compass/. It runs in Chrome on Android (or Chrome/Edge on a Windows PC with Bluetooth).

## 1. Wiring

| GY-273 pin | ESP32 pin |
|---|---|
| VCC | 3V3 (not 5V) |
| GND | GND |
| SDA | GPIO23 |
| SCL | GPIO19 |
| DRDY | not connected |

These are the pins your board uses. If you rewire to other common pins (such as GPIO21/22), that's fine. The program tries the common pin pairs and prints which ones it found. To force your own pins, change `SDA_PIN` and `SCL_PIN` near the top of `main.py`.

Mount the GY-273 flat. The **X arrow** printed on the board is the direction the compass points.

Optional, for later: an MPU6050 (GY-521) on the same four wires adds tilt correction, so the compass stays accurate when it isn't level. It is detected automatically. Mount it flat next to the GY-273 with its X and Y arrows pointing the same way.

## 2. Put MicroPython on the ESP32 (once)

Skip this if your ESP32 already runs MicroPython.

1. Install Python from python.org if you haven't (tick "Add Python to PATH").
2. Open **Command Prompt** and run:
   ```
   pip install esptool mpremote
   ```
3. Download the latest ESP32 firmware `.bin` from https://micropython.org/download/ESP32_GENERIC/
4. Find the COM port: plug in the ESP32, open **Device Manager > Ports (COM & LPT)** and look for "USB-SERIAL CH340 (COMx)".
5. Erase and flash (replace `COM5` and the file name with yours):
   ```
   python -m esptool --port COM5 erase_flash
   python -m esptool --port COM5 --baud 460800 write_flash 0x1000 ESP32_GENERIC-xxxxxxxx.bin
   ```
   If it says "Failed to connect", hold the **BOOT** button on the ESP32 while it tries.

## 3. Copy the compass program

From the folder containing `main.py`:

```
python -m mpremote connect COM5 cp main.py :main.py
python -m mpremote connect COM5 reset
python -m mpremote connect COM5 repl
```

The last command shows the live output, for example:

```
GY-273 found with SDA=GPIO21 SCL=GPIO22
Magnetometer chip: QMC5883L
Tilt sensor: none (keep the compass level for accurate readings)
Bluetooth: advertising as ESP32-Compass
Heading: 123.4  raw x=-512 y=230 z=-1400
```

Press **Ctrl+]** to leave. Close the REPL before copying files again (only one program can use the COM port at a time).

If it says "No GY-273 found", check the wiring and that VCC goes to 3V3.

## 4. Open the app and connect

1. On your Android phone, open the app page in **Chrome** (it must be served over https, for example from GitHub Pages). Turn on Bluetooth and Location.
2. Tap **Connect to compass** and pick **ESP32-Compass**.
3. Tip: Chrome menu > **Add to Home screen** makes it open like a normal app.

iPhone: Safari has no Bluetooth support for web pages. Use the free **Bluefy** browser app instead.

## 5. Calibrate (important)

Tap **Calibrate** in the app and follow the steps. It shows a ring that fills in as you turn the compass, then a check step. Calibrate again whenever you put it in a new case or mount it near anything metal.

No phone handy? Hold the ESP32's **BOOT** button for 1 second to start calibration, turn it round in every direction, and it saves itself after 60 seconds (the blue LED flashes while it calibrates).

If the number goes **down** when you turn clockwise, tap **Reverse direction**.

## 6. Declination (optional)

The compass points to magnetic north. For true north, look up your declination at https://www.ngdc.noaa.gov/geomag/calculators/magcalc.shtml, enter it in the app (east positive, west negative) and tap **Save**. It's stored on the ESP32.

## Troubleshooting

- **Reading jumps around or is way off:** move away from metal, magnets, speakers and laptops, then calibrate again. The USB cable and the PC itself can affect it too.
- **ESP32-Compass doesn't appear:** make sure the program is running (check the REPL), that phone Bluetooth and Location are on, and that no other phone is connected to it.
- **Reading changes when tilted:** without an MPU6050 the compass must be held level.
