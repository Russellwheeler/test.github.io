# Settings to change before copying to the CYD. Calibration (speed, incline zero, HR strap, touch)
# is done on the device's Setup screen and saved in settings.json.

# ---- Emulation: no sensors yet ----
SIMULATE = True          # True: fake treadmill, driven by on-screen buttons or a built-in workout
SIM_HR = False           # True: also fake heart rate when no strap is connected (don't upload as real!)

# ---- Wiring (CYD connectors: CN1 = GND, IO22, IO27, 3V3 / P3 = GND, IO35, IO22, IO21) ----
SPEED_PIN = 35           # pulse sensor. IO35 has no pull-up: fit 10k from IO35 to 3V3
SPEED_DEBOUNCE_US = 1500 # ignore pulses closer than this (reed-switch bounce)
I2C_SDA = 27             # MPU-6050 tilt sensor
I2C_SCL = 22
MPU_ADDR = 0x68          # 0x69 if the module's AD0 pin is tied high
INCLINE_AXIS = 0         # 0: sensor X axis runs along the belt, 1: Y axis does

# ---- You ----
BODY_WEIGHT_KG = 75      # for calories
DEFAULT_MPH = False
UTC_OFFSET_H = 0         # standard time offset from UTC (UK = 0, Central Europe = 1, US Eastern = -5)
DST = "EU"               # "EU", "US" or None
ACTIVITY_NAME = "Treadmill run"

# ---- Recording ----
START_SPEED_KMH = 0.8    # belt faster than this for START_DELAY_S starts a recording
START_DELAY_S = 3
PAUSE_DELAY_S = 3        # belt stopped this long = paused
AUTO_FINISH_MIN = 5      # paused this long = run finished, saved and uploaded
MIN_RUN_SECONDS = 60     # shorter runs are thrown away
DEFAULT_M_PER_PULSE = 0.150

# ---- Display ----
# Most CYDs (one micro-USB) are ILI9341. The two-USB "CYD2USB" is ST7789: set DISPLAY = "ST7789".
DISPLAY = "ILI9341"
MADCTL = 0x28            # screen orientation. Upside down? try 0xE8. Mirrored? try 0x68 or 0xA8.
