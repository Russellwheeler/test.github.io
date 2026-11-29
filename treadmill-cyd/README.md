# Treadmill recorder for the ESP32 "Cheap Yellow Display"

Turns a plain (non-smart) treadmill into one that logs every run to **intervals.icu**, with no phone.
An ESP32-2432S028R ("CYD") reads the belt speed from a pulse sensor, the deck incline from an MPU-6050,
and your heart rate from a Bluetooth strap. It shows everything on its touchscreen, then builds a
**FIT** file (sport *running*, sub-sport *treadmill*) and uploads it over WiFi when you finish.

## What it does
- **Starts by itself** when the belt runs faster than 0.8 km/h for 3 s, and **pauses** when the belt stops.
- **Finishes** after 5 minutes paused, or when you **hold** the red *Finish & upload* button for 1.5 s.
- **Uploads** the FIT file to intervals.icu. If WiFi or intervals.icu is down, the run stays on the CYD
  and is retried at the next boot, after the next run, or when you tap *Upload now*.
- **Survives power cuts:** data is flushed every 10 s, and an interrupted run is recovered on the next boot.
- **Records per second:** time, distance, speed, incline (grade), altitude derived from the incline, and
  heart rate. It also stores calories (ACSM equations), total climb, and average/max speed and HR.
- **Pairs with one strap:** it pairs with the first HR strap it finds and then ignores everyone else's.

## Parts
| Part | Notes |
|---|---|
| ESP32-2432S028R (CYD) | The common 2.8" one. For the two-USB "CYD2USB" version set `CYD_ST7789 1` in `src/config.h`. |
| Speed sensor | A **reed switch + small magnet** (easiest), or a 3.3 V hall sensor (e.g. DRV5032, AH3366), or a TCRT5000 IR module and a strip of white tape. Avoid the A3144 hall sensor, which needs 4.5 V or more. |
| 10 kΩ resistor | Pull-up for the speed input. |
| MPU-6050 module (GY-521) | Tilt sensor for the incline. Optional: without it, incline is recorded as 0. |
| Bluetooth HR strap | Any strap that broadcasts standard BLE heart rate (Polar H9/H10, Garmin HRM-Dual/Pro, Wahoo, Coospo…). |
| Wires | The CYD comes with JST 1.25 mm pigtails for its connectors. |

## Wiring
The CYD has two spare connectors. **CN1** has `GND, IO22, IO27, 3V3` and **P3** has `GND, IO35, IO22, IO21`.

| From | To CYD |
|---|---|
| MPU-6050 VCC | CN1 3V3 |
| MPU-6050 GND | CN1 GND |
| MPU-6050 SDA | CN1 IO27 |
| MPU-6050 SCL | CN1 IO22 |
| Speed sensor signal | P3 IO35, **plus a 10 kΩ resistor from IO35 to 3V3** (IO35 has no internal pull-up) |
| Speed sensor other leg / GND | P3 GND |
| Hall/IR sensor VCC (if it has one) | 3V3 |

Leave IO21 alone: it drives the backlight on most CYDs.

### Mounting
- **Speed:** stick a magnet to the front or rear roller's end cap or pulley, and fix the reed switch 2–5 mm
  from it so it closes once per turn. More magnets give smoother speed readings at walking pace.
  The motor flywheel spins faster, which also helps. You don't need to know the roller size,
  because you calibrate on the screen (see below).
- **Incline:** screw or glue the MPU-6050 flat to the deck or frame, the part that tilts when the incline motor moves,
  with its **X arrow pointing along the belt** (or set `INCLINE_AXIS 1` if the Y arrow points along it).
  A rigid spot near the front gives cleaner readings than the deck itself.
- **Safety:** keep wires away from the motor and its controller board, which carries mains voltage. Unplug the
  treadmill before opening the motor hood. Don't splice into the console's own speed-sensor wire unless you've
  measured its voltage first: many run at 5 V or more and would damage the ESP32 without a divider.

## Flashing
1. Install [VS Code](https://code.visualstudio.com/) and the **PlatformIO** extension (or `pip install platformio`).
2. Copy `src/secrets.example.h` to `src/secrets.h` and fill in:
   - your WiFi name and password (2.4 GHz only; the ESP32 has no 5 GHz radio)
   - your intervals.icu **API key** and athlete id, from *intervals.icu → Settings → Developer Settings*
3. If needed, adjust `src/config.h`: body weight (for calories), time zone (default UK), mph, timings.
4. Plug in the CYD and run **PlatformIO: Upload** (or `pio run -t upload`). `pio device monitor` shows the log.

`secrets.h` is git-ignored, so your key won't end up on GitHub.

## First start
1. **Touch calibration:** on first boot, tap the arrows in each corner. To redo it later, touch the screen
   during the start-up splash, or use *Setup → Touch cal*.
2. Open **Setup**:
   - **Speed:** run the belt at a steady speed shown on the console (10 km/h by default, change it with −/+),
     tap **Calibrate** and wait 20 s. This saves the metres per pulse. Check the result against the console
     at a couple of speeds. Consoles are often a few percent out, so if you trust a footpod or a measured
     belt more, calibrate against that.
   - **Incline:** set the treadmill to 0 % and tap **Set as 0 %**. Then raise the incline. If the reading
     goes negative, tap **Flip**.
   - **Heart rate:** wear the strap. It pairs with the first one it sees. Tap **Forget** to pair a different one.
3. Tap **Done**, step on and start the belt. The status bar shows **Recording**.

## Notes
- The clock is set over the internet (NTP) when the CYD starts, so it needs WiFi at least once per power-up for
  correct start times. A run recorded with no clock still gets its time fixed when WiFi comes back,
  as long as the CYD hasn't been switched off in between.
- Re-uploading the same run is harmless: each run has a unique `external_id` (`cyd-<start time>`).
- Storage holds roughly 15 hours of runs waiting to upload.
- WiFi is switched off while you run, so it doesn't interfere with the HR strap's Bluetooth.

## Code layout
| File | |
|---|---|
| `src/main.cpp` | Screens, touch, the auto start/pause/finish logic, the upload queue |
| `src/sensors.h` | Pulse timing → speed, MPU-6050 → incline (heavily smoothed for footstrike vibration) |
| `src/hr.h` | BLE heart-rate strap (NimBLE), in its own task |
| `src/net.h` | WiFi, NTP, multipart upload to `POST /api/v1/athlete/{id}/activities` |
| `src/fit_builder.h` | FIT encoder (portable C++) |
| `src/certs.h` | Root certificates used to verify intervals.icu's HTTPS certificate |
| `host_test/` | Builds a FIT file on a PC and decodes it with `fitdecode` (`pip install fitdecode`) |
