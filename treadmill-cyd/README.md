# Treadmill recorder for the ESP32 "Cheap Yellow Display" (MicroPython)

Turns a plain (non-smart) treadmill into one that logs every run to **intervals.icu**, with no phone.
An ESP32-2432S028R ("CYD") reads the belt speed and incline, plus your heart rate from a Bluetooth strap.
It shows everything on its touchscreen, then builds a **FIT** file (sport *running*, sub-sport *treadmill*)
and uploads it over WiFi when you finish.

**No sensors yet?** It ships in **emulation mode** (`SIMULATE = True` in `config.py`). A fake treadmill
stands in for the belt and incline, so you can test everything (screen, HR strap, recording, the FIT file
and the intervals.icu upload) before any wiring.

## What it does
- **Starts by itself** when the belt runs faster than 0.8 km/h for 3 s, and **pauses** when the belt stops.
- **Finishes** after 5 minutes paused, or when you **hold** *Hold: finish* for 1.5 s.
- **Uploads** the FIT file to intervals.icu. If WiFi or intervals.icu is down, the run stays on the CYD
  and is retried at the next boot, after the next run, or when you tap *Upload now*.
- **Survives power cuts:** data is flushed every 10 s, and an interrupted run is recovered on the next boot.
- **Records per second:** time, distance, speed, incline (grade), altitude derived from the incline, and
  heart rate. It also stores calories (ACSM equations), total climb, and average/max speed and HR.
- **Pairs with one strap:** it pairs with the first HR strap it finds and then ignores everyone else's.

## Emulation mode
The main screen gets an extra row of buttons, a bit like a treadmill console:

| Button | Does |
|---|---|
| blue **−** / **+** | belt speed down/up 0.5 km/h (or 0.5 mph). The belt ramps up like a real one. |
| purple **−** / **+** | incline down/up 0.5 % |
| **AUTO** | runs a built-in 15-minute workout: a warm-up, 4 × 1 min fast / 1 min easy, two hill blocks and a cool-down. Then it stops the belt, so the recorder pauses and, 5 minutes later, saves and uploads on its own. Tap **STOP** to end it early. |

Speed and incline come from the emulator. Heart rate still comes from your real strap if one is nearby.
Set `SIM_HR = True` to fake heart rate too, but don't let fake heart rate reach your real training load.
Every emulated run uploads to intervals.icu as a real activity, so delete the test activities there
afterwards, or set `ACTIVITY_NAME = "TEST"` while you're trying it out.

When the sensors are fitted, set `SIMULATE = False` and calibrate them on the Setup screen (below).

## Install
1. **Flash MicroPython 1.23 or newer** (the *ESP32 / ESP32_GENERIC* build) from
   [micropython.org/download/ESP32_GENERIC](https://micropython.org/download/ESP32_GENERIC/):
   ```
   pip install esptool mpremote
   esptool.py --chip esp32 erase_flash
   esptool.py --chip esp32 write_flash -z 0x1000 ESP32_GENERIC-<version>.bin
   ```
2. Copy `secrets_example.py` to `secrets.py` and fill in:
   - your WiFi name and password (2.4 GHz only; the ESP32 has no 5 GHz radio)
   - your intervals.icu **API key** and athlete id, from *intervals.icu → Settings → Developer Settings*
3. Check `config.py`: `SIMULATE`, body weight (for calories), time zone (`UTC_OFFSET_H` + `DST`), mph.
4. Copy the program to the CYD and start it:
   ```
   mpremote cp main.py config.py secrets.py fit.py net.py certs.py display.py touch.py sensors.py hr.py :
   mpremote reset
   ```
   `mpremote repl` shows its log. To stop it and get a prompt, press Ctrl-C.

`secrets.py` is git-ignored, so your key won't end up on GitHub.

## First start
1. **Touch calibration:** tap the three crosses. To redo it later, touch the screen during the
   start-up splash, or use *Setup → Touch*.
2. If the picture is upside down or mirrored, change `MADCTL` in `config.py`. For a two-USB "CYD2USB"
   board, set `DISPLAY = "ST7789"`.
3. **Heart rate:** wear the strap. It pairs with the first one it sees. *Setup → Reset* pairs a different one.

## Fitting the real sensors
### Parts
| Part | Notes |
|---|---|
| Speed sensor | A **reed switch + small magnet** (easiest), or a 3.3 V hall sensor (e.g. DRV5032, AH3366), or a TCRT5000 IR module and a strip of white tape. Avoid the A3144 hall sensor, which needs 4.5 V or more. |
| 10 kΩ resistor | Pull-up for the speed input. |
| MPU-6050 module (GY-521) | Tilt sensor for the incline. Optional: without it, incline is recorded as 0. |

### Wiring
The CYD has two spare connectors. **CN1** has `GND, IO22, IO27, 3V3` and **P3** has `GND, IO35, IO22, IO21`.

| From | To CYD |
|---|---|
| MPU-6050 VCC / GND | CN1 3V3 / CN1 GND |
| MPU-6050 SDA | CN1 IO27 |
| MPU-6050 SCL | CN1 IO22 |
| Speed sensor signal | P3 IO35, **plus a 10 kΩ resistor from IO35 to 3V3** (IO35 has no internal pull-up) |
| Speed sensor other leg / GND | P3 GND |

Leave IO21 alone: it drives the backlight.

### Mounting
- **Speed:** stick a magnet to a roller's end cap or pulley, and fix the reed switch 2–5 mm from it.
  More magnets, or the faster-spinning motor flywheel, give smoother readings at walking pace.
- **Incline:** fix the MPU-6050 flat to the part of the frame that tilts, with its **X arrow pointing along
  the belt** (or set `INCLINE_AXIS = 1` if the Y arrow points along it).
- **Safety:** keep wires away from the motor and its controller board, which carries mains voltage.
  Unplug the treadmill before opening the motor hood. Don't splice into the console's own speed-sensor
  wire unless you've measured its voltage first: many run at 5 V or more.

### Calibrating (Setup screen, with `SIMULATE = False`)
- **Speed:** run the belt at a steady speed shown on the console (10 km/h by default, change it with −/+),
  tap **Cal** and wait 20 s. Check the result at a couple of speeds.
- **Incline:** set the treadmill to 0 % and tap **Zero**. Raise the incline. If the reading goes negative,
  tap **Flip**.

## Notes
- The clock is set from the internet (NTP) at start-up, so it needs WiFi once per power-up for correct
  start times.
- HTTPS is verified: `certs.py` holds the main root certificates, and the CYD remembers which one works.
- Re-uploading the same run is harmless: each run has a unique `external_id` (`cyd-<start time>`).
- Bluetooth is switched off during the upload, and WiFi is switched off while you run. This keeps
  memory free for HTTPS and stops the two radios from interfering.

## Files
| File | |
|---|---|
| `main.py` | Screens, touch, auto start/pause/finish, the upload queue |
| `sensors.py` | Real sensors (pulse timing, MPU-6050) and the emulated treadmill |
| `hr.py` | Bluetooth heart-rate strap |
| `net.py` | WiFi, NTP, time zone/DST, upload to `POST /api/v1/athlete/{id}/activities` |
| `fit.py` | FIT encoder |
| `display.py`, `touch.py` | ILI9341/ST7789 display and XPT2046 touch drivers |
| `config.py`, `secrets_example.py`, `certs.py` | Settings, credentials template, root certificates |
| `tools/test_fit.py` | Desktop test: builds a FIT file and checks it with `fitdecode` (`pip install fitdecode`) |
