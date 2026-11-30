#include <ArduinoGraphics.h>
#include <Arduino_LED_Matrix.h>
#include <Arduino_RouterBridge.h>
#include "MPU6050.h"

// Two jobs:
//  1. LED matrix: Python sends text with show_text(); loop() scrolls it; Python polls text_busy().
//  2. MPU-6050 IMU: Python pulls samples with read_samples() and works out yaw/tilt itself.
//
// IMU WIRING: VCC -> 3.3V, GND -> GND, SDA/SCL -> the SDA/SCL pins next to AREF. AD0 open (0x68).

const uint16_t RATE_HZ = 100;
const int MAX_PER_CALL = 40;  // samples per read_samples() call

Arduino_LED_Matrix matrix;
MPU6050 imu(Wire);
volatile bool imu_ok = false;  // Bridge calls check this before touching I2C
String imu_info = "starting the IMU";

String pendingText;
volatile bool haveNew = false;
volatile bool busy = false;

void show_text(String text) {
  pendingText = text;
  busy = true;
  haveNew = true;
}

bool text_busy() {
  return busy;
}

String imu_status() {
  return imu_info;
}

// Everything in the FIFO since the last call, oldest first:
//   "<overflow 0|1>|ax,ay,az,gx,gy,gz;ax,..."   or "E|" if the IMU is not working.
// Raw counts (gyro bias removed). Python converts: 4096 counts/g, 32.8 counts per deg/s.
String read_samples() {
  if (!imu_ok) return "E|";
  bool overflow = imu.fifoOverflowed();
  if (overflow) imu.fifoReset();

  static MPU6050::Raw buf[MAX_PER_CALL];
  int n = imu.readFifoRaw(buf, MAX_PER_CALL);
  String out = overflow ? "1|" : "0|";
  out.reserve(2 + n * 38);
  for (int i = 0; i < n; i++) {
    MPU6050::Raw r = imu.unbiased(buf[i]);
    if (i) out += ';';
    out += String(r.ax) + ',' + String(r.ay) + ',' + String(r.az) + ',' +
           String(r.gx) + ',' + String(r.gy) + ',' + String(r.gz);
  }
  return out;
}

// Called at boot and again from loop() every 2 s until it works (the sensor may power up late).
void try_imu() {
  bool ok = imu.begin(RATE_HZ, MPU6050::ACCEL_8G, MPU6050::GYRO_1000DPS);
  if (ok) {
    imu.calibrateGyro(200);  // 2 s: keep the robot still at power-on
    imu.fifoBegin();
    imu_info = "ok whoami=0x" + String(imu.whoAmI(), HEX);
  } else {
    imu_info = "no MPU-6050 at 0x68: check wiring";
  }
  imu_ok = ok;
}

void setup() {
  matrix.begin();
  matrix.clear();

  Bridge.begin();
  Bridge.provide("show_text", show_text);
  Bridge.provide("text_busy", text_busy);
  Bridge.provide("imu_status", imu_status);
  Bridge.provide("read_samples", read_samples);

  try_imu();
}

void loop() {
  if (haveNew) {
    haveNew = false;
    String text = pendingText;

    matrix.textFont(Font_5x7);
    matrix.textScrollSpeed(60);
    matrix.beginDraw();
    matrix.stroke(0xFFFFFFFF);
    matrix.beginText(0, 1, 0xFFFFFF);
    matrix.print("   " + text + "   ");
    matrix.endText(SCROLL_LEFT);
    matrix.endDraw();
    matrix.clear();

    busy = false;
    return;
  }

  static unsigned long last_try = 0;
  if (!imu_ok && millis() - last_try > 2000) {
    last_try = millis();
    try_imu();
  }
}
