# Smart Treadmill

A phone web app that controls a Bluetooth **FTMS** treadmill (most modern smart treadmills: NordicTrack/iFit
with FTMS enabled, Technogym, Horizon, Kingsmith/WalkingPad, Sole, Echelon, etc.).

Open `https://<your-pages-site>/treadmill/` in **Chrome on Android** (or **Bluefy** on iPhone).
Tap *Add to Home screen* for a full-screen app. Use **Demo** to try it without a treadmill.

## Features
- Live speed, pace, incline, time, distance, heart rate and calories (ACSM walking/running equations).
- Big **Faster/Slower** and **Incline** buttons (hold to repeat), quick-speed buttons, Start/Pause and Stop.
- **Workouts**: presets (intervals, hill pyramid, tempo, walk/jog, incline walk) or your own, written as
  `5m@6/1, 6x(1m@14/1, 2m@8), 5m@5` (duration@speed/incline%). The app beeps 3-2-1 before each step,
  and Faster/Slower shift the whole workout's pace.
- **HR target**: pair a heart-rate strap and the app adjusts speed every 10 s to hold your target heart rate,
  staying between the min and max speeds you set.
- If you change speed or incline on the treadmill console, the app follows that change instead of overriding it.
  Pressing stop on the console or pulling the safety key pauses the app.
- **Finish & upload** builds a **FIT** file and uploads it to **intervals.icu** (add your athlete id and API key
  under *Settings & export*). Runs that can't upload yet are kept on the phone and retried. **Save .fit** downloads the file.
- **Auto-finish:** when the belt has been stopped for 5 minutes (configurable), the run is finished and uploaded.
- Works with the [ESP32 treadmill bridge](../esp32-ftms/), which turns a plain treadmill into a Bluetooth one.
- km/h or mph; keyboard/remote keys (↑↓ speed, →← incline, Space start/pause, Esc stop).

## Notes
- intervals.icu might block uploads made directly from a web page (CORS). If that happens the app says so;
  tap **Save .fit** and upload the file at intervals.icu instead.
- Some treadmills share their data over FTMS but won't take commands. The app detects this and runs read-only.
- Keep the safety clip on. If Bluetooth drops, the phone can't stop the belt.
