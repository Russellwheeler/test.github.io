// Settings you may want to change before flashing. Calibration values (speed, incline zero,
// HR strap, touch) are set on the device's Setup screen and kept across reboots.
#pragma once

// ---- Wiring (CYD connectors: CN1 = GND, IO22, IO27, 3V3 · P3 = GND, IO35, IO22, IO21) ----
#define SPEED_PIN          35     // speed sensor output. IO35 has no pull-up: fit 10k from IO35 to 3V3
#define SPEED_DEBOUNCE_US  1500   // ignore pulses closer than this (reed-switch bounce)
#define SPEED_EDGE         FALLING
#define I2C_SDA            27     // MPU-6050 tilt sensor on CN1
#define I2C_SCL            22
#define MPU_ADDR           0x68   // 0x69 if the module's AD0 pin is tied high
#define INCLINE_AXIS       0      // 0: sensor X axis runs along the belt, 1: Y axis does

// ---- You ----
#define BODY_WEIGHT_KG     75.0f  // for calories
#define DEFAULT_MPH        false  // true to show mph / miles (can be changed on Setup screen)
#define TIMEZONE           "GMT0BST,M3.5.0/1,M10.5.0"   // POSIX TZ string (UK)
#define ACTIVITY_NAME      "Treadmill run"

// ---- Recording ----
#define START_SPEED_KMH    0.8f   // belt faster than this for START_DELAY_S starts a recording
#define START_DELAY_S      3
#define PAUSE_DELAY_S      3      // belt stopped this long = paused
#define AUTO_FINISH_MIN    5      // paused this long = run finished, saved and uploaded
#define MIN_RUN_SECONDS    60     // shorter runs are thrown away
#define DEFAULT_M_PER_PULSE 0.150f // until you calibrate on the Setup screen

// ---- Display variant ----
// Most CYDs (one micro-USB) use ILI9341. The two-USB "CYD2USB" uses ST7789 with inverted colours.
#define CYD_ST7789         0
