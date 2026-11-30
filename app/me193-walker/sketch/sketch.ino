#include <ArduinoGraphics.h>
#include <Arduino_LED_Matrix.h>
#include <Arduino_RouterBridge.h>
#include <Servo.h>
#include "MPU6050.h"

// Three jobs:
//  1. LED matrix: Python sends text with show_text(); loop() scrolls it; Python polls text_busy().
//  2. MPU-6050 IMU: Python pulls samples with read_samples() and works out yaw/tilt itself.
//  3. Walking: Python calls gait_start(); loop() runs a non-blocking gait on 4 servos.
//
// IMU WIRING: VCC -> 3.3V, GND -> GND, SDA/SCL -> the SDA/SCL pins next to AREF. AD0 open (0x68).
// SERVO WIRING: signal pins below, servo power from a SEPARATE 5 V supply (>= 3 A), grounds shared with the board.

// ===================== SERVO PINS (defaults: change to match your wiring) =====================
const int PIN_LIFT_L = 3;    // left  lift servo (in the central body)
const int PIN_LIFT_R = 5;    // right lift servo (in the central body)
const int PIN_SWING_L = 6;   // left  leg swing servo
const int PIN_SWING_R = 9;   // right leg swing servo

// ===================== CALIBRATION: tune these on the real robot ==============================
// Servo index order everywhere below: 0 = lift L, 1 = lift R, 2 = swing L, 3 = swing R.
// Lift: angle with the legs RAISED (body resting on its skids) and PLANTED (body lifted on the legs).
// The two sides are probably mirrored, hence different numbers. Start with small differences.
const int LIFT_UP[2]   = {100, 80};
const int LIFT_DOWN[2] = {70, 110};
// Swing: centre angle and how far each leg swings forward/back from it.
const int SWING_CENTER[2] = {90, 90};
const int SWING_AMP = 20;
// Which way is "forward"? Swing direction is not known yet: flip a sign (1 <-> -1) if a leg goes the wrong way.
const int SWING_SIGN[2] = {1, -1};
// Hard limits: no servo is ever commanded outside this range, whatever else is wrong.
const int SERVO_MIN = 30;
const int SERVO_MAX = 150;
// Safety: a gait never runs longer than this, and never more than MAX_STEPS steps.
const unsigned long MAX_RUN_MS = 30000;
const int MAX_STEPS = 5;
// Speed in degrees per 20 ms tick for speed 1, 2, 3.
const float SPEED_DEG[3] = {1.5f, 3.0f, 5.0f};
const unsigned long SETTLE_MS = 80;  // pause after planting so the body settles
// ==============================================================================================

const uint16_t RATE_HZ = 100;
const int MAX_PER_CALL = 40;  // IMU samples per read_samples() call

Arduino_LED_Matrix matrix;
MPU6050 imu(Wire);
volatile bool imu_ok = false;
String imu_info = "starting the IMU";

String pendingText;
volatile bool haveNew = false;
volatile bool busy = false;

// ----------------------------------- gait state machine -----------------------------------
enum Phase { IDLE, RAISE, REACH, PLANT, PUSH, FINISH_RAISE, FINISH_CENTER };

Servo servos[4];
const int servoPins[4] = {PIN_LIFT_L, PIN_LIFT_R, PIN_SWING_L, PIN_SWING_R};
float cur[4];
int target[4];
bool servosAttached = false;

Phase phase = IDLE;
int stepsLeft = 0;
int dirL = 1, dirR = 1;       // +1 swing forward, -1 backward (per leg): walk (1,1), back (-1,-1), turns differ
float speedDeg = 3.0f;
unsigned long nextTick = 0, dwellUntil = 0, runStart = 0;
volatile bool gaitBusy = false;

// Requests from the Bridge thread. loop() is the only code that touches the servos.
volatile int pendingCmd = 0;  // 0 none, 1 start, 2 stop (return to rest), 3 servos off
volatile int reqDirL = 1, reqDirR = 1, reqSteps = 1, reqSpeed = 2;

int restAngle(int i) {
  return i < 2 ? LIFT_UP[i] : SWING_CENTER[i - 2];
}

void writeServo(int i, float angle) {
  int a = constrain((int)(angle + 0.5f), SERVO_MIN, SERVO_MAX);
  servos[i].write(a);
}

void attachServos() {
  if (servosAttached) return;
  for (int i = 0; i < 4; i++) {
    cur[i] = restAngle(i);
    target[i] = (int)cur[i];
    writeServo(i, cur[i]);
    servos[i].attach(servoPins[i]);
  }
  servosAttached = true;
}

void detachServos() {
  for (int i = 0; i < 4 && servosAttached; i++) servos[i].detach();
  servosAttached = false;
}

void aimLift(const int* angles) {
  target[0] = angles[0];
  target[1] = angles[1];
}

void aimSwing(int sign) {  // sign +1: reach forward, -1: push back
  target[2] = SWING_CENTER[0] + SWING_SIGN[0] * dirL * sign * SWING_AMP;
  target[3] = SWING_CENTER[1] + SWING_SIGN[1] * dirR * sign * SWING_AMP;
}

void enterPhase(Phase p) {
  phase = p;
  switch (p) {
    case RAISE:
    case FINISH_RAISE:
      aimLift(LIFT_UP);
      break;
    case REACH:
      aimSwing(+1);
      break;
    case PLANT:
      aimLift(LIFT_DOWN);
      break;
    case PUSH:
      aimSwing(-1);
      break;
    case FINISH_CENTER:
      target[2] = SWING_CENTER[0];
      target[3] = SWING_CENTER[1];
      break;
    case IDLE:
      gaitBusy = false;
      break;
  }
}

void advance() {
  switch (phase) {
    case RAISE: enterPhase(REACH); break;
    case REACH: enterPhase(PLANT); break;
    case PLANT:
      dwellUntil = millis() + SETTLE_MS;
      enterPhase(PUSH);
      break;
    case PUSH:
      stepsLeft--;
      enterPhase(stepsLeft > 0 ? RAISE : FINISH_RAISE);
      break;
    case FINISH_RAISE: enterPhase(FINISH_CENTER); break;
    case FINISH_CENTER: enterPhase(IDLE); break;
    case IDLE: break;
  }
}

void startGait() {
  attachServos();
  dirL = reqDirL;
  dirR = reqDirR;
  stepsLeft = constrain(reqSteps, 1, MAX_STEPS);
  speedDeg = SPEED_DEG[constrain(reqSpeed, 1, 3) - 1];
  runStart = millis();
  dwellUntil = 0;
  enterPhase(RAISE);
}

void gaitTick() {
  int cmd = pendingCmd;
  if (cmd != 0) {
    pendingCmd = 0;
    if (cmd == 1) {
      startGait();
    } else if (cmd == 2) {
      if (phase != IDLE) {
        stepsLeft = 0;
        enterPhase(FINISH_RAISE);  // soft stop: raise the legs, centre the swing
      } else {
        gaitBusy = false;
      }
    } else if (cmd == 3) {
      phase = IDLE;
      detachServos();   // limp: nothing fights a fall
      gaitBusy = false;
    }
  }
  if (phase == IDLE || !servosAttached) return;

  unsigned long now = millis();
  if (now - runStart > MAX_RUN_MS) {  // watchdog: never run forever
    stepsLeft = 0;
    runStart = now;
    enterPhase(FINISH_RAISE);
  }
  if (now < nextTick) return;
  nextTick = now + 20;
  if (now < dwellUntil) return;

  bool arrived = true;
  for (int i = 0; i < 4; i++) {
    float diff = target[i] - cur[i];
    if (fabsf(diff) > speedDeg) {
      cur[i] += diff > 0 ? speedDeg : -speedDeg;
      arrived = false;
    } else {
      cur[i] = target[i];
    }
    writeServo(i, cur[i]);
  }
  if (arrived) advance();
}

// ---------------------------------- Bridge functions ----------------------------------
void show_text(String text) {
  pendingText = text;
  busy = true;
  haveNew = true;
}

bool text_busy() {
  return busy;
}

// kind: "fwd", "back", "left", "right". Returns false if busy or the arguments are bad.
bool gait_start(String kind, int steps, int speed) {
  if (gaitBusy || pendingCmd != 0) return false;
  if (kind == "fwd")        { reqDirL = 1;  reqDirR = 1; }
  else if (kind == "back")  { reqDirL = -1; reqDirR = -1; }
  else if (kind == "left")  { reqDirL = -1; reqDirR = 1; }
  else if (kind == "right") { reqDirL = 1;  reqDirR = -1; }
  else return false;
  reqSteps = constrain(steps, 1, MAX_STEPS);
  reqSpeed = constrain(speed, 1, 3);
  gaitBusy = true;
  pendingCmd = 1;
  return true;
}

void gait_stop() {
  pendingCmd = 2;
}

void servos_off() {
  pendingCmd = 3;
}

bool gait_busy() {
  return gaitBusy;
}

String gait_pose() {
  return String((int)cur[0]) + "," + String((int)cur[1]) + "," + String((int)cur[2]) + "," +
         String((int)cur[3]) + " phase=" + String((int)phase) + " left=" + String(stepsLeft);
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
  Bridge.provide("gait_start", gait_start);
  Bridge.provide("gait_stop", gait_stop);
  Bridge.provide("servos_off", servos_off);
  Bridge.provide("gait_busy", gait_busy);
  Bridge.provide("gait_pose", gait_pose);

  try_imu();
}

void loop() {
  gaitTick();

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
