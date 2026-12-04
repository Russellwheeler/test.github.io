# Settings for the ESP32 Bluetooth treadmill bridge. Edit before copying to the board.

# ---- Emulation: no sensors yet ----
# True: a fake treadmill. The phone app can set its speed and incline (Faster/Slower,
# workouts, HR target), and the BOOT button starts/stops a built-in 15-minute workout.
SIMULATE = True
# With SIMULATE: take the incline from the real MPU-6050 instead of emulating it, so you can test the
# tilt sensor before the speed sensor is fitted. Tilt the sensor by hand and watch the incline on the phone.
# Falls back to the emulated incline if no MPU-6050 answers.
REAL_INCLINE = True

DEVICE_NAME = "ESP32 Treadmill"   # what the phone shows when you connect

# The board connects to your Bluetooth heart-rate strap and passes heart rate to the phone with the
# treadmill data. It pairs with the first strap it finds; hold BOOT for 8 s to pair a different one.
HR_STRAP = True

# ---- Wiring (ESP32 DevKit) ----
SPEED_PIN = 27           # speed sensor to D27 and GND (internal pull-up; GPIO 34-39 need a 10k to 3V3)
SPEED_DEBOUNCE_US = 1500 # ignore pulses closer than this (reed-switch bounce)
I2C_SDA = 21             # MPU-6050 / MPU-6500 tilt sensor
I2C_SCL = 22
MPU_ADDR = 0x68          # 0x69 if the module's AD0 pin is tied high
INCLINE_AXIS = 0         # 0: sensor X axis runs along the belt, 1: Y axis does
INCLINE_FLIP = False     # True if the incline reads negative going uphill
LED_PIN = 2              # blue LED on the board
BUTTON_PIN = 0           # BOOT button

# ---- Calibration (real sensors) ----
DEFAULT_M_PER_PULSE = 0.150  # replaced by holding BOOT for 3 s with the belt at CAL_SPEED_KMH
CAL_SPEED_KMH = 10.0

# ---- What the treadmill reports it can do ----
MAX_SPEED_KMH = 20.0
MIN_INCLINE = -3.0
MAX_INCLINE = 15.0
