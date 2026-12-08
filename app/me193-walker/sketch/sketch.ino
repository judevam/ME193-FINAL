// DISPLAY SWITCH: 0 = built-in LED matrix, 1 = SSD1306-compatible OLED (default; U8g2 library, listed in sketch.yaml).
// The OLED answered the I2C scan at 0x3C. Screen size assumed 128 x 64 (see the U8G2_... line below).
#define USE_OLED 1

#include <Wire.h>
#if USE_OLED
#include <U8g2lib.h>
#else
#include <ArduinoGraphics.h>
#include <Arduino_LED_Matrix.h>
#endif
#include <Arduino_RouterBridge.h>
#include "MPU6050.h"

// SERVO DRIVER SWITCH: 1 = PCA9685 16-channel I2C driver board (default), 0 = servos wired straight to the pins below.
#define USE_PCA9685 1
#if !USE_PCA9685
#include <Servo.h>
#endif

// Three jobs:
//  1. OLED (SSD1306, 128x64, I2C 0x3C): Python sends text with show_text(); loop() shows it for a
//     moment (non-blocking, so the legs keep moving) and Python polls text_busy().
//     OLED WIRING: VCC -> 3.3V, GND -> GND, SDA/SCL on the same pins as the IMU (shared I2C bus).
//  2. MPU-6050 IMU: Python pulls samples with read_samples() and works out yaw/tilt itself.
//  3. Walking: Python calls gait_start(); loop() runs a non-blocking gait on 4 servos.
//
// IMU WIRING: VCC -> 3.3V, GND -> GND, SDA/SCL -> the SDA/SCL pins next to AREF. AD0 open (0x68).
// PCA9685 WIRING: VCC -> 3.3V (logic), GND -> GND, SDA/SCL on the same I2C pins as the IMU (address 0x40).
//   Servo power goes to the board's V+ screw terminal from the 5 V battery (NOT through the Q), grounds shared.
//   Servos plug into channels 0-3 (see PCA_CH below). Do not send an I2C "general call" (address 0) on this bus.
// DIRECT WIRING (USE_PCA9685 0): signal pins below, servo power from a SEPARATE 5 V supply, grounds shared.

// ===================== PCA9685 SETTINGS =====================================================
const uint8_t PCA_ADDR = 0x40;                 // default address; changes if you bridged A0-A5 solder pads
const int PCA_CH[4] = {0, 1, 2, 3};            // channel on the board for servo 0 swing L, 1 lift L, 2 lift R, 3 swing R
const int SERVO_US_MIN = 500;                  // pulse width (microseconds) at 0 degrees
const int SERVO_US_MAX = 2500;                 // pulse width at 180 degrees (tune if your servos buzz at the ends)

// ===================== SERVO PINS (only used when USE_PCA9685 is 0) =========================
const int PIN_LIFT_L = 3;    // left  lift servo (in the central body)
const int PIN_LIFT_R = 5;    // right lift servo (in the central body)
const int PIN_SWING_L = 6;   // left  leg swing servo
const int PIN_SWING_R = 9;   // right leg swing servo

// ===================== CALIBRATION: tune these on the real robot ==============================
// Servo index order everywhere (matches the PCA9685 channel each servo is plugged into):
//   0 = swing L, 1 = lift L, 2 = lift R, 3 = swing R.
// The LIFT_* and SWING_* arrays below are in (left, right) order.
const int IX_SWING_L = 0, IX_LIFT_L = 1, IX_LIFT_R = 2, IX_SWING_R = 3;
// Lift: angle with the legs RAISED (body resting on its skids) and PLANTED (body lifted on the legs).
// The two sides are probably mirrored, hence different numbers. Start with small differences.
const int LIFT_UP[2]   = {140, 55};
const int LIFT_DOWN[2] = {100, 105};
// Swing: centre angle and how far each leg swings forward/back from it.
const int SWING_CENTER[2] = {94, 95};
// DEFAULT gait numbers. The real ones come from python/tuning.json (written by tools/calibrate_ui.py) and are sent to
// the sketch at start-up with set_gait(), separately for forward, back, left and right.
const int SWING_AMP = 30;          // how far a leg reaches forward of centre
const int SWING_PUSH_BACK = 8;     // how far PAST centre it pushes back while planted (small keeps the body from tipping)
const int SWING_TRIM[2] = {0, 0};  // per-leg steering trim (left, right), added to the reach
// Which way is "forward"? Swing direction is not known yet: flip a sign (1 <-> -1) if a leg goes the wrong way.
const int SWING_SIGN[2] = {1, -1};
// Hard limits: no servo is ever commanded outside this range, whatever else is wrong.
const int SERVO_MIN = 30;
const int SERVO_MAX = 150;
// Per-servo limits for YOUR mechanism (index 0 swing L, 1 lift L, 2 lift R, 3 swing R). Once you know how far each
// linkage can safely travel, narrow these so nothing, not even a typo, can push a linkage into its stop.
const int SERVO_LIM_MIN[4] = {34, 45, 55, 35};
const int SERVO_LIM_MAX[4] = {144, 145, 145, 145};
// Calibration moves (servo_test) never go further than this from where the servo is now, per command.
const int MAX_TEST_STEP = 15;
// Safety: a gait never runs longer than this, and never more than MAX_STEPS steps.
const unsigned long MAX_RUN_MS = 30000;
const int MAX_STEPS = 5;
// Speed in degrees per 20 ms tick for speed 1, 2, 3.
const float SPEED_DEG[3] = {1.5f, 3.0f, 5.0f};
const unsigned long SETTLE_MS = 80;  // pause after planting so the body settles
// ==============================================================================================

const uint16_t RATE_HZ = 100;
const int MAX_PER_CALL = 40;  // IMU samples per read_samples() call

#if USE_OLED
const uint8_t OLED_ADDR = 0x3C;            // some modules are 0x3D: change here if the screen stays blank
const unsigned long TEXT_HOLD_MS = 2500;   // how long a message stays on the screen
// SSD1306-compatible, 128x64, hardware I2C on Wire. (For a 128x32 screen use U8G2_SSD1306_128X32_UNIVISION_F_HW_I2C.)
// The Adafruit SSD1306 library does not compile on the UNO Q core, which is why this uses U8g2.
U8G2_SSD1306_128X64_NONAME_F_HW_I2C oled(U8G2_R0, U8X8_PIN_NONE);
bool oled_ok = false;
bool showingText = false;
unsigned long textUntil = 0;
#else
Arduino_LED_Matrix matrix;
#endif
MPU6050 imu(Wire);
volatile bool imu_ok = false;
String imu_info = "starting the IMU";

String pendingText;
volatile bool haveNew = false;
volatile bool busy = false;

// ----------------------------------- gait state machine -----------------------------------
enum Phase { IDLE, RAISE, REACH, PLANT, PUSH, FINISH_RAISE, FINISH_CENTER };

#if !USE_PCA9685
Servo servos[4];
const int servoPins[4] = {PIN_LIFT_L, PIN_LIFT_R, PIN_SWING_L, PIN_SWING_R};
#endif
float cur[4];
int target[4];
bool servosAttached = false;
volatile bool testMove = false;   // a single-servo test move (servo_test) is running
volatile int reqTestIdx = 0, reqTestAngle = 90;

// The Bridge thread (read_samples) and loop() both use the I2C bus. This tiny lock keeps their transactions apart.
volatile int wireLock = 0;
void lockWire()   { while (__sync_lock_test_and_set(&wireLock, 1)) delay(1); }
void unlockWire() { __sync_lock_release(&wireLock); }

#if USE_PCA9685
bool pca_ok = false;
bool pcaWrite(uint8_t reg, uint8_t val) {
  lockWire();
  Wire.beginTransmission(PCA_ADDR);
  Wire.write(reg);
  Wire.write(val);
  bool ok = Wire.endTransmission() == 0;
  unlockWire();
  return ok;
}
bool pcaInit() {
  if (!pcaWrite(0x00, 0x10)) return false;   // MODE1: sleep, so the prescaler can be set
  pcaWrite(0xFE, 121);                       // PRESCALE: 25 MHz / (4096 * 50 Hz) - 1 = 121 -> 50 Hz servo pulses
  pcaWrite(0x01, 0x04);                      // MODE2: totem-pole outputs
  pcaWrite(0x00, 0x20);                      // wake up, auto-increment on
  delay(5);
  pcaWrite(0x00, 0xA0);                      // restart
  return true;
}
// one channel: pulse of `us` microseconds every 20 ms, or us = 0 for "no pulse" (servo goes limp)
void pcaPulse(int ch, int us) {
  int ticks = us > 0 ? (int)((long)us * 4096L / 20000L) : 0;
  lockWire();
  Wire.beginTransmission(PCA_ADDR);
  Wire.write((uint8_t)(0x06 + 4 * ch));      // LEDn_ON_L, auto-increments through ON_H, OFF_L, OFF_H
  Wire.write((uint8_t)0);
  Wire.write((uint8_t)0);
  if (us > 0) {
    Wire.write((uint8_t)(ticks & 0xFF));
    Wire.write((uint8_t)(ticks >> 8));
  } else {
    Wire.write((uint8_t)0);
    Wire.write((uint8_t)0x10);               // full-off bit
  }
  Wire.endTransmission();
  unlockWire();
}
#endif

Phase phase = IDLE;
int stepsLeft = 0;
int dirL = 1, dirR = 1;       // +1 swing forward, -1 backward (per leg): walk (1,1), back (-1,-1), turns differ
float speedDeg = 3.0f;
unsigned long nextTick = 0, dwellUntil = 0, runStart = 0;
volatile bool gaitBusy = false;

// Gait numbers per kind of move (0 forward, 1 back, 2 left, 3 right). Defaults here, replaced by set_gait().
volatile int gReach[4], gPush[4], gTrimL[4], gTrimR[4];
volatile int settleMs = SETTLE_MS;
int curKind = 0;
void initGait() {
  for (int k = 0; k < 4; k++) {
    gReach[k] = SWING_AMP;
    gPush[k] = SWING_PUSH_BACK;
    gTrimL[k] = SWING_TRIM[0];
    gTrimR[k] = SWING_TRIM[1];
  }
}

// Keyframe moves (waves, dances, ...): up to MAXK poses, each "reach these 4 angles in ms milliseconds".
const int MAXK = 24;
int mkMs[MAXK];
int mkA[MAXK][4];                    // angle per servo, -1 = leave that servo where it is
volatile int mkN = 0, mkRepeat = 1;
volatile bool mkRest = true;         // go back to the rest pose afterwards
bool moveActive = false;
int moveKey = 0, moveRep = 0;
unsigned long moveT0 = 0, moveDur = 1;
float moveFrom[4], moveTo[4];
const float MOVE_MS_PER_DEG = 7.0f;  // a move never goes faster than ~140 degrees per second, whatever the keyframe says

// Requests from the Bridge thread. loop() is the only code that touches the servos.
volatile int pendingCmd = 0;  // 0 none, 1 start gait, 2 stop (return to rest), 3 servos off, 4 test one servo, 5 start move
volatile int reqDirL = 1, reqDirR = 1, reqSteps = 1, reqSpeed = 2, reqKind = 0;

int restAngle(int i) {
  switch (i) {
    case IX_LIFT_L:  return LIFT_UP[0];
    case IX_LIFT_R:  return LIFT_UP[1];
    case IX_SWING_L: return SWING_CENTER[0];
    default:         return SWING_CENTER[1];   // IX_SWING_R
  }
}

bool chOn[4] = {false, false, false, false};   // is this servo getting pulses (holding), or limp?

void writeServo(int i, float angle) {
  int a = constrain((int)(angle + 0.5f), SERVO_LIM_MIN[i], SERVO_LIM_MAX[i]);   // hard limit, whatever else is wrong
#if USE_PCA9685
  pcaPulse(PCA_CH[i], SERVO_US_MIN + (long)(SERVO_US_MAX - SERVO_US_MIN) * a / 180);
#else
  servos[i].write(a);
#endif
}

// Start holding one servo at `angle` right now. The first pulse makes a servo jump to that angle at full speed,
// so the angle must be (about) where the servo physically is. Returns false if there is no driver board.
bool startServo(int i, int angle) {
#if USE_PCA9685
  if (!pca_ok) return false;                // no driver board: never pretend to move
#endif
  cur[i] = target[i] = constrain(angle, SERVO_LIM_MIN[i], SERVO_LIM_MAX[i]);
  writeServo(i, cur[i]);
#if !USE_PCA9685
  servos[i].attach(servoPins[i]);
#endif
  chOn[i] = true;
  servosAttached = true;
  return true;
}

void stopServo(int i) {
  if (!chOn[i]) return;
#if USE_PCA9685
  pcaPulse(PCA_CH[i], 0);                   // no pulse: the servo goes limp
#else
  servos[i].detach();
#endif
  chOn[i] = false;
}

// For walking: every servo holds, and slides to its rest pose. Servos that were limp jump there (their real
// position is unknown); servos already holding (from calibration) move there at gait speed.
void attachServos() {
  for (int i = 0; i < 4; i++) {
    if (!chOn[i]) {
      if (!startServo(i, restAngle(i))) return;
    } else {
      target[i] = restAngle(i);
    }
  }
  servosAttached = true;
}

void detachServos() {
  for (int i = 0; i < 4; i++) stopServo(i);
  servosAttached = false;
}

void aimLift(const int* angles) {
  target[IX_LIFT_L] = angles[0];
  target[IX_LIFT_R] = angles[1];
}

void aimSwing(int sign) {  // sign +1: reach forward, -1: push back
  // The legs reach `reach` degrees forward of centre, but push back only `push` degrees past centre.
  // Pushing all the way back to -reach leaves the feet far behind the body's centre of mass, and the body tips
  // forward onto its face while it is up on its legs.
  int k = curKind;
  int offL = sign > 0 ? gReach[k] + gTrimL[k] : -gPush[k];
  int offR = sign > 0 ? gReach[k] + gTrimR[k] : -gPush[k];
  target[IX_SWING_L] = SWING_CENTER[0] + SWING_SIGN[0] * dirL * offL;
  target[IX_SWING_R] = SWING_CENTER[1] + SWING_SIGN[1] * dirR * offR;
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
      target[IX_SWING_L] = SWING_CENTER[0];
      target[IX_SWING_R] = SWING_CENTER[1];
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
      dwellUntil = millis() + settleMs;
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

// ----- keyframe moves -----
void moveBegin() {                    // start the keyframe moveKey: glide from where the servos are to its angles
  float maxd = 0;
  for (int i = 0; i < 4; i++) {
    moveFrom[i] = cur[i];
    int a = mkA[moveKey][i];
    moveTo[i] = (a < 0 || !chOn[i]) ? cur[i] : constrain(a, SERVO_LIM_MIN[i], SERVO_LIM_MAX[i]);
    maxd = max(maxd, fabsf(moveTo[i] - moveFrom[i]));
  }
  unsigned long minMs = (unsigned long)(maxd * MOVE_MS_PER_DEG);
  moveDur = max((unsigned long)mkMs[moveKey], max(minMs, 50UL));
  moveT0 = millis();
}

void moveFinish() {
  moveActive = false;
  for (int i = 0; i < 4; i++) target[i] = (int)(cur[i] + 0.5f);
  if (mkRest) {                       // glide back to the rest pose with the normal soft-stop sequence
    speedDeg = SPEED_DEG[1];
    stepsLeft = 0;
    runStart = millis();
    enterPhase(FINISH_RAISE);
  } else {
    gaitBusy = false;
  }
}

void startMove() {
  for (int i = 0; i < 4; i++) {
    if (!chOn[i] && !startServo(i, restAngle(i))) {   // limp servos jump to their rest angle first
      gaitBusy = false;
      return;
    }
  }
  phase = IDLE;
  testMove = false;
  moveKey = 0;
  moveRep = 0;
  runStart = millis();
  moveActive = true;
  moveBegin();
}

void moveTick(unsigned long now) {
  float p = (float)(now - moveT0) / (float)moveDur;
  if (p > 1.0f) p = 1.0f;
  float e = p * p * (3.0f - 2.0f * p);          // ease in and out
  for (int i = 0; i < 4; i++) {
    if (!chOn[i]) continue;
    cur[i] = moveFrom[i] + (moveTo[i] - moveFrom[i]) * e;
    writeServo(i, cur[i]);
  }
  if (p < 1.0f) return;
  moveKey++;
  if (moveKey >= mkN) {
    moveRep++;
    if (moveRep < mkRepeat) {
      moveKey = 0;
      moveBegin();
    } else {
      moveFinish();
    }
  } else {
    moveBegin();
  }
}

void startGait() {
  attachServos();
  curKind = constrain(reqKind, 0, 3);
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
      testMove = false;
      if (moveActive) {                // stop a keyframe move where it is, then glide to rest
        moveActive = false;
        for (int i = 0; i < 4; i++) target[i] = (int)(cur[i] + 0.5f);
        speedDeg = SPEED_DEG[1];
        stepsLeft = 0;
        runStart = millis();
        enterPhase(FINISH_RAISE);
      } else if (phase != IDLE) {
        stepsLeft = 0;
        enterPhase(FINISH_RAISE);  // soft stop: raise the legs, centre the swing
      } else {
        gaitBusy = false;
      }
    } else if (cmd == 5) {
      startMove();
    } else if (cmd == 3) {
      phase = IDLE;
      testMove = false;
      moveActive = false;
      detachServos();   // limp: nothing fights a fall
      gaitBusy = false;
    } else if (cmd == 4) {          // calibration: ONE servo, small slow steps, other servos untouched
      int i = reqTestIdx;
      int a = constrain(reqTestAngle, SERVO_LIM_MIN[i], SERVO_LIM_MAX[i]);
      if (!chOn[i]) {
        startServo(i, a);           // first command = where this servo starts (instant; give its real position)
        gaitBusy = false;
      } else {
        target[i] = constrain(a, (int)cur[i] - MAX_TEST_STEP, (int)cur[i] + MAX_TEST_STEP);
        speedDeg = SPEED_DEG[0];
        runStart = millis();
        testMove = true;            // gaitBusy stays true until it arrives
      }
    }
  }
  if (!servosAttached) return;
  unsigned long now = millis();
  if (moveActive) {                                    // a keyframe move is running
    if (now - runStart > MAX_RUN_MS) {
      moveFinish();                                    // watchdog: never run forever
    } else if (now >= nextTick) {
      nextTick = now + 20;
      moveTick(now);
    }
    return;
  }
  if (phase == IDLE && !testMove) return;

  if (phase != IDLE && now - runStart > MAX_RUN_MS) {  // watchdog: never run forever
    stepsLeft = 0;
    runStart = now;
    enterPhase(FINISH_RAISE);
  }
  if (now < nextTick) return;
  nextTick = now + 20;
  if (now < dwellUntil) return;

  bool arrived = true;
  for (int i = 0; i < 4; i++) {
    if (!chOn[i]) continue;      // limp servos are left alone
    float diff = target[i] - cur[i];
    if (fabsf(diff) > speedDeg) {
      cur[i] += diff > 0 ? speedDeg : -speedDeg;
      arrived = false;
    } else {
      cur[i] = target[i];
    }
    writeServo(i, cur[i]);
  }
  if (arrived) {
    if (testMove) {              // the test move is done; the servo holds its angle until servos_off / stop
      testMove = false;
      gaitBusy = false;
    } else {
      advance();
    }
  }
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

// Which I2C addresses answer? e.g. "0x3c 0x40 0x68" (OLED 0x3c or 0x3d, PCA9685 0x40, MPU-6050 0x68).
String i2c_scan() {
  String found;
  lockWire();
  for (uint8_t a = 0x08; a < 0x78; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      if (found.length()) found += " ";
      found += "0x" + String(a, HEX);
    }
  }
  unlockWire();
  return found.length() ? found : String("nothing answered");
}

// "ok", or why the servos cannot move.
String servo_info() {
#if USE_PCA9685
  return pca_ok ? String("ok") : String("no PCA9685 at 0x") + String(PCA_ADDR, HEX) + ": check wiring and restart";
#else
  return String("ok");
#endif
}

// Move ONE servo (0 swing L, 1 lift L, 2 lift R, 3 swing R) to an angle, slowly, for calibration.
// The other three servos go to their rest pose first if the servos were not already on.
bool servo_test(int idx, int angle) {
  if (gaitBusy || pendingCmd != 0 || idx < 0 || idx > 3) return false;
#if USE_PCA9685
  if (!pca_ok) return false;
#endif
  reqTestIdx = idx;
  reqTestAngle = angle;
  gaitBusy = true;
  pendingCmd = 4;
  return true;
}

// The gait numbers, as "reach,push,trimL,trimR" for forward, back, left, right (separated by ;) then "|settle ms".
String get_gait() {
  String s;
  for (int k = 0; k < 4; k++) {
    if (k) s += ";";
    s += String((int)gReach[k]) + "," + String((int)gPush[k]) + "," + String((int)gTrimL[k]) + "," + String((int)gTrimR[k]);
  }
  return s + "|" + String((int)settleMs);
}

// Set the gait numbers for one kind of move (0 forward, 1 back, 2 left, 3 right); kind -1 sets only the settle time
// (ms, -1 to leave it). Everything is limited to a safe range. Takes effect on the next step. Returns get_gait().
String set_gait(int kind, int reach, int push, int trimL, int trimR, int settle) {
  if (kind >= 0 && kind < 4) {
    gReach[kind] = constrain(reach, 0, 45);
    gPush[kind] = constrain(push, -10, 25);
    gTrimL[kind] = constrain(trimL, -15, 15);
    gTrimR[kind] = constrain(trimR, -15, 15);
  }
  if (settle >= 0) settleMs = constrain(settle, 0, 500);
  return get_gait();
}

// Play a keyframe move: "<repeat>|<rest 0/1>|<ms>:<a0>,<a1>,<a2>,<a3>;<ms>:..." where an angle of - leaves that servo alone.
// Angles are limited by each servo's limits and the move never goes faster than ~140 degrees per second.
bool play_keys(String spec) {
  if (gaitBusy || pendingCmd != 0) return false;
#if USE_PCA9685
  if (!pca_ok) return false;
#endif
  int b1 = spec.indexOf('|');
  int b2 = spec.indexOf('|', b1 + 1);
  if (b1 < 0 || b2 < 0) return false;
  int rep = constrain(spec.substring(0, b1).toInt(), 1, 5);
  bool rest = spec.substring(b1 + 1, b2).toInt() != 0;
  String body = spec.substring(b2 + 1);
  int n = 0, pos = 0;
  while (pos < (int)body.length() && n < MAXK) {
    int semi = body.indexOf(';', pos);
    if (semi < 0) semi = body.length();
    String key = body.substring(pos, semi);
    pos = semi + 1;
    int colon = key.indexOf(':');
    if (colon < 0) return false;
    int ms = constrain(key.substring(0, colon).toInt(), 50, 5000);
    String ang = key.substring(colon + 1);
    int p2 = 0;
    for (int i = 0; i < 4; i++) {
      int comma = ang.indexOf(',', p2);
      String tok = comma < 0 ? ang.substring(p2) : ang.substring(p2, comma);
      p2 = comma < 0 ? ang.length() : comma + 1;
      tok.trim();
      mkA[n][i] = (tok.length() == 0 || tok == "-") ? -1 : tok.toInt();
    }
    mkMs[n] = ms;
    n++;
  }
  if (n == 0) return false;
  mkN = n;
  mkRepeat = rep;
  mkRest = rest;
  gaitBusy = true;
  pendingCmd = 5;
  return true;
}

// kind: "fwd", "back", "left", "right". Returns false if busy or the arguments are bad.
bool gait_start(String kind, int steps, int speed) {
  if (gaitBusy || pendingCmd != 0) return false;
#if USE_PCA9685
  if (!pca_ok) return false;
#endif
  if (kind == "fwd")        { reqDirL = 1;  reqDirR = 1;  reqKind = 0; }
  else if (kind == "back")  { reqDirL = -1; reqDirR = -1; reqKind = 1; }
  // Measured on the real robot: left leg forward + right leg back turns it LEFT (the first guess had these two swapped).
  else if (kind == "left")  { reqDirL = 1;  reqDirR = -1; reqKind = 2; }
  else if (kind == "right") { reqDirL = -1; reqDirR = 1;  reqKind = 3; }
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
  // angle of each servo, or "off" if it is limp
  String s;
  for (int i = 0; i < 4; i++) {
    if (i) s += ",";
    s += chOn[i] ? String((int)(cur[i] + 0.5f)) : String("off");
  }
  return s + " phase=" + String((int)phase) + " left=" + String(stepsLeft);
}

String imu_status() {
  return imu_info;
}

// Everything in the FIFO since the last call, oldest first:
//   "<overflow 0|1>|ax,ay,az,gx,gy,gz;ax,..."   or "E|" if the IMU is not working.
// Raw counts (gyro bias removed). Python converts: 4096 counts/g, 32.8 counts per deg/s.
String read_samples() {
  if (!imu_ok) return "E|";
  lockWire();                                // loop() talks to the servo driver on the same bus
  bool overflow = imu.fifoOverflowed();
  if (overflow) imu.fifoReset();

  static MPU6050::Raw buf[MAX_PER_CALL];
  int n = imu.readFifoRaw(buf, MAX_PER_CALL);
  unlockWire();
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

// ------------------------------------ the robot's face and screen effects ------------------------------------
// Python sets the mood with set_face() / set_face_for(); loop() draws it. The face is always on:
//   idle, think, walk, happy, refuse   (the originals)
//   sleepy, angry, love, surprised, wink, dizzy, sad, cool
// On top of the face the screen can show an "overlay" for a few seconds, then the face comes back:
//   a scene (set_scene): matrix rain, starfield, radar, heartbeat
//   a drawing made of lines and shapes (draw_prog)
//   a 128x64 picture sent in pieces (canvas_set, then canvas_show)
// Animations are only drawn while the legs are still: a full screen update takes about 100 ms on this I2C bus.
// Messages (show_text) take over the screen for a moment, then the face (or the overlay) comes back.
#if USE_OLED
enum Face { FACE_IDLE, FACE_THINK, FACE_WALK, FACE_HAPPY, FACE_REFUSE,
            FACE_SLEEPY, FACE_ANGRY, FACE_LOVE, FACE_SURPRISED, FACE_WINK, FACE_DIZZY, FACE_SAD, FACE_COOL };
volatile int faceMode = FACE_IDLE;
volatile bool faceChanged = true;
volatile unsigned long faceUntil = 0;        // every mood except idle/think/walk goes back to idle at this time (0 = stays)
unsigned long lastFrame = 0;
const int EYE_X[2] = {20, 76}, EYE_Y = 8, EYE_W = 32, EYE_H = 28;

enum Overlay { OV_NONE, OV_SCENE, OV_PROG, OV_CANVAS };
enum Scene { SCENE_MATRIX = 1, SCENE_STARS, SCENE_RADAR, SCENE_PULSE };
volatile int overlay = OV_NONE;
volatile int sceneId = 0;
volatile bool overlayChanged = false;
volatile unsigned long overlayDurMs = 10000; // 0 = until changed
unsigned long overlayUntil = 0;
bool overlayFirst = false;
String progText;
uint8_t canvas[1024];                        // a 128x64 picture, 1 bit per pixel (XBM layout: 16 bytes per row, lowest bit first)

void sendBuf() {
  lockWire();
  oled.sendBuffer();
  unlockWire();
}

void eye(int k, int h) {                      // a filled rounded eye of height h, centred vertically
  oled.drawRBox(EYE_X[k], EYE_Y + (EYE_H - h) / 2, EYE_W, h, h < 8 ? 1 : 5);
}

void heart(int cx, int cy, int r) {           // two discs and a triangle
  oled.drawDisc(cx - r, cy, r);
  oled.drawDisc(cx + r, cy, r);
  oled.drawTriangle(cx - 2 * r + 1, cy + r / 3, cx + 2 * r - 1, cy + r / 3, cx, cy + 2 * r + 3);
}

void smile(int y) {
  oled.drawLine(46, y, 82, y);
  oled.drawLine(46, y, 43, y - 3);
  oled.drawLine(82, y, 85, y - 3);
}

void frown(int y) {
  oled.drawLine(46, y, 82, y);
  oled.drawLine(46, y, 43, y + 3);
  oled.drawLine(82, y, 85, y + 3);
}

void drawFace(int mode, unsigned long t) {
  oled.clearBuffer();
  oled.setDrawColor(1);
  if (mode == FACE_IDLE) {
    bool blink = (t % 4300) < 140;
    for (int k = 0; k < 2; k++) eye(k, blink ? 4 : EYE_H);
    smile(52);
  } else if (mode == FACE_THINK) {
    int phase = (t / 40) % 40;                // pupils glance left and right
    int dx = (phase < 20 ? phase : 40 - phase) - 10;
    for (int k = 0; k < 2; k++) {
      oled.drawRFrame(EYE_X[k], EYE_Y, EYE_W, EYE_H, 5);
      oled.drawBox(EYE_X[k] + EYE_W / 2 - 4 + dx, EYE_Y + EYE_H / 2 - 4, 8, 8);
    }
    int dotsN = (t / 350) % 4;                // "." ".." "..." then none
    for (int d = 0; d < dotsN; d++) oled.drawDisc(54 + d * 10, 54, 2);
  } else if (mode == FACE_WALK) {
    for (int k = 0; k < 2; k++) eye(k, 14);
    oled.drawLine(50, 52, 78, 52);
    oled.drawHLine(0, 18, 12);  oled.drawHLine(2, 26, 10);      // speed lines
    oled.drawHLine(116, 18, 12); oled.drawHLine(116, 26, 10);
  } else if (mode == FACE_HAPPY) {
    for (int k = 0; k < 2; k++) {             // ^ ^ eyes
      int x = EYE_X[k];
      for (int w = 0; w < 3; w++) {
        oled.drawLine(x, EYE_Y + 22 + w, x + EYE_W / 2, EYE_Y + 6 + w);
        oled.drawLine(x + EYE_W / 2, EYE_Y + 6 + w, x + EYE_W, EYE_Y + 22 + w);
      }
    }
    oled.drawLine(42, 48, 52, 56);            // big smile
    oled.drawLine(52, 56, 76, 56);
    oled.drawLine(76, 56, 86, 48);
  } else if (mode == FACE_SLEEPY) {
    for (int k = 0; k < 2; k++) oled.drawBox(EYE_X[k], EYE_Y + EYE_H / 2 - 1, EYE_W, 3);   // closed eyes
    oled.drawCircle(64, 52, 3);
    oled.setFont(u8g2_font_6x10_tr);          // z z Z floating up and to the right
    int zs = (t / 500) % 4;
    for (int i = 0; i < zs && i < 3; i++) oled.drawStr(98 + i * 9, 24 - i * 9, i == 2 ? "Z" : "z");
  } else if (mode == FACE_ANGRY) {
    for (int k = 0; k < 2; k++) eye(k, EYE_H);
    oled.setDrawColor(0);                     // cut the inner top corners off: slanted eyebrows
    oled.drawTriangle(EYE_X[0] - 1, EYE_Y - 1, EYE_X[0] + EYE_W + 1, EYE_Y - 1, EYE_X[0] + EYE_W + 1, EYE_Y + 14);
    oled.drawTriangle(EYE_X[1] - 1, EYE_Y - 1, EYE_X[1] + EYE_W + 1, EYE_Y - 1, EYE_X[1] - 1, EYE_Y + 14);
    oled.setDrawColor(1);
    frown(54);
  } else if (mode == FACE_LOVE) {
    int r = 6 + (t / 180) % 3;                // the hearts beat
    heart(36, 18, r);
    heart(92, 18, r);
    smile(54);
  } else if (mode == FACE_SURPRISED) {
    for (int k = 0; k < 2; k++) {
      oled.drawCircle(EYE_X[k] + EYE_W / 2, 22, 14);
      oled.drawDisc(EYE_X[k] + EYE_W / 2, 22, 3);
    }
    oled.drawLine(24, 3, 46, 3);              // raised eyebrows
    oled.drawLine(82, 3, 104, 3);
    oled.drawCircle(64, 52, 6);
  } else if (mode == FACE_WINK) {
    eye(0, EYE_H);
    oled.drawBox(EYE_X[1], EYE_Y + EYE_H / 2 - 2, EYE_W, 4);
    oled.drawLine(EYE_X[1] + EYE_W + 4, EYE_Y + 2, EYE_X[1] + EYE_W + 9, EYE_Y - 2);        // a little sparkle
    oled.drawLine(EYE_X[1] + EYE_W + 4, EYE_Y - 2, EYE_X[1] + EYE_W + 9, EYE_Y + 2);
    smile(52);
  } else if (mode == FACE_DIZZY) {
    for (int k = 0; k < 2; k++) {             // X eyes
      int x = EYE_X[k];
      for (int w = -1; w <= 1; w++) {
        oled.drawLine(x + w, EYE_Y, x + EYE_W + w, EYE_Y + EYE_H);
        oled.drawLine(x + EYE_W + w, EYE_Y, x + w, EYE_Y + EYE_H);
      }
    }
    for (int x = 40; x < 90; x++) {           // wobbly mouth
      int y = 52 + (int)(3.0f * sinf(x * 0.35f + t / 90.0f));
      oled.drawPixel(x, y);
      oled.drawPixel(x, y + 1);
    }
    for (int i = 0; i < 3; i++) {             // stars circling the head
      float a = t / 220.0f + i * 2.094f;
      oled.drawPixel(64 + (int)(58 * cosf(a)), 6 + (int)(4 * sinf(a)));
      oled.drawPixel(65 + (int)(58 * cosf(a)), 6 + (int)(4 * sinf(a)));
    }
  } else if (mode == FACE_SAD) {
    for (int k = 0; k < 2; k++) eye(k, EYE_H);
    oled.setDrawColor(0);                     // cut the outer top corners off: droopy eyebrows
    oled.drawTriangle(EYE_X[0] - 1, EYE_Y - 1, EYE_X[0] + 24, EYE_Y - 1, EYE_X[0] - 1, EYE_Y + 14);
    oled.drawTriangle(EYE_X[1] + EYE_W + 1, EYE_Y - 1, EYE_X[1] + 8, EYE_Y - 1, EYE_X[1] + EYE_W + 1, EYE_Y + 14);
    oled.setDrawColor(1);
    frown(54);
    int ty = 38 + (t / 70) % 16;              // a tear running down
    oled.drawDisc(EYE_X[0] + 6, ty, 2);
  } else if (mode == FACE_COOL) {
    oled.drawRBox(10, 8, 46, 24, 7);          // sunglasses
    oled.drawRBox(72, 8, 46, 24, 7);
    oled.drawBox(56, 14, 16, 4);
    oled.drawHLine(0, 14, 10);
    oled.drawHLine(118, 14, 10);
    oled.setDrawColor(0);
    oled.drawLine(16, 26, 26, 12);            // a glint on each lens
    oled.drawLine(78, 26, 88, 12);
    oled.setDrawColor(1);
    oled.drawLine(46, 52, 82, 50);            // smirk
    oled.drawLine(82, 50, 86, 46);
  } else {                                    // FACE_REFUSE
    for (int k = 0; k < 2; k++) eye(k, 4);
    frown(54);
  }
  sendBuf();
}

// ----------------------------------------- scenes -----------------------------------------
const int MCOLS = 21, MROWS = 8, MTRAIL = 7;
int mHead[MCOLS];
uint8_t mSpeed[MCOLS];
uint16_t sceneFrame = 0;
const char MCH[] = "0123456789ABCDEFGHJKLMNPRSTUVWXYZ<>=+*#$%&@";
struct Star { int16_t x, y, z; };
Star stars[40];
uint8_t ecgY[128];
const int8_t ECG[40] = {0,0,0,0,-2,-4,-4,-2,0,0,0,0,0,2,-30,26,6,0,0,0,0,0,-3,-6,-8,-8,-6,-3,0,0,0,0,0,0,0,0,0,0,0,0};
uint16_t ecgPos = 0;

void respawnStar(int i, bool anywhere) {
  stars[i].x = random(-64, 64);
  stars[i].y = random(-32, 32);
  stars[i].z = anywhere ? random(6, 64) : 64;
}

void sceneInit(int id) {
  sceneFrame = 0;
  if (id == SCENE_MATRIX) {
    for (int c = 0; c < MCOLS; c++) { mHead[c] = -(int)random(0, 14); mSpeed[c] = 1 + random(0, 3); }
  } else if (id == SCENE_STARS) {
    for (int i = 0; i < 40; i++) respawnStar(i, true);
  } else if (id == SCENE_PULSE) {
    for (int i = 0; i < 128; i++) ecgY[i] = 32;
    ecgPos = 0;
  }
}

void drawScene(int id, unsigned long t) {
  oled.clearBuffer();
  oled.setDrawColor(1);
  sceneFrame++;
  if (id == SCENE_MATRIX) {
    oled.setFont(u8g2_font_5x7_tr);
    for (int c = 0; c < MCOLS; c++) {
      for (int r = 0; r < MTRAIL; r++) {
        int row = mHead[c] - r;
        if (row < 0 || row >= MROWS) continue;
        char ch = MCH[random(0, (int)sizeof(MCH) - 1)];
        if (r == 0) {                         // the bright head of each stream: an inverted character
          oled.drawBox(c * 6, row * 8, 5, 8);
          oled.setDrawColor(0);
          oled.drawGlyph(c * 6, row * 8 + 7, ch);
          oled.setDrawColor(1);
        } else if (r < 3 || random(0, 10) < MTRAIL - r + 1) {
          oled.drawGlyph(c * 6, row * 8 + 7, ch);
        }
      }
      if (sceneFrame % mSpeed[c] == 0) mHead[c]++;
      if (mHead[c] - MTRAIL >= MROWS) { mHead[c] = -(int)random(0, 6); mSpeed[c] = 1 + random(0, 3); }
    }
  } else if (id == SCENE_STARS) {
    for (int i = 0; i < 40; i++) {
      int z = stars[i].z;
      int sx = 64 + (int)stars[i].x * 32 / z, sy = 32 + (int)stars[i].y * 32 / z;
      int px = 64 + (int)stars[i].x * 32 / (z + 4), py = 32 + (int)stars[i].y * 32 / (z + 4);
      if (z > 40) oled.drawPixel(sx, sy);
      else if (z > 20) oled.drawLine(px, py, sx, sy);
      else { oled.drawLine(px, py, sx, sy); oled.drawDisc(sx, sy, 1); }
      stars[i].z -= 2;
      if (stars[i].z <= 3 || sx < 0 || sx > 127 || sy < 0 || sy > 63) respawnStar(i, false);
    }
  } else if (id == SCENE_RADAR) {
    oled.drawCircle(64, 32, 30);
    oled.drawCircle(64, 32, 15);
    oled.drawHLine(34, 32, 60);
    oled.drawVLine(64, 2, 60);
    float sweep = t / 700.0f;
    for (int k = 0; k < 3; k++) {             // the sweep arm and its fading trail
      float a = sweep - k * 0.12f;
      if (k == 0) {
        oled.drawLine(64, 32, 64 + (int)(30 * cosf(a)), 32 + (int)(30 * sinf(a)));
      } else {
        oled.drawLine(64, 32, 64 + (int)(30 * cosf(a)) / 1, 32 + (int)(30 * sinf(a)) / 1);
      }
    }
    const float BA[3] = {0.7f, 2.3f, 4.4f};   // three contacts that light up when the sweep passes them
    const int BR[3] = {20, 12, 26};
    for (int b = 0; b < 3; b++) {
      float d = fmodf(sweep - BA[b], 6.2832f);
      if (d < 0) d += 6.2832f;
      if (d < 1.4f) oled.drawDisc(64 + (int)(BR[b] * cosf(BA[b])), 32 + (int)(BR[b] * sinf(BA[b])), d < 0.5f ? 3 : 2);
    }
  } else if (id == SCENE_PULSE) {
    for (int i = 0; i < 128 - 3; i++) ecgY[i] = ecgY[i + 3];      // scroll left, add three new columns on the right
    for (int i = 125; i < 128; i++) { ecgY[i] = 32 + ECG[ecgPos % 40]; ecgPos++; }
    for (int x = 1; x < 128; x++) oled.drawLine(x - 1, ecgY[x - 1], x, ecgY[x]);
    oled.drawDisc(127, ecgY[127], 2);
    oled.setFont(u8g2_font_5x7_tr);
    oled.drawStr(0, 7, "CLARS");
  }
  sendBuf();
}

// ----------------------------------------- drawings from a small program -----------------------------------------
// ops separated by ';'  (numbers in pixels, 0..127 across, 0..63 down):
//   p x y | l x0 y0 x1 y1 | h x y len | v x y len | r x y w h | R x y w h (filled) | o x y w h rad | O x y w h rad (filled)
//   c x y r | C x y r (filled) | e x y rx ry | E x y rx ry (filled) | T x0 y0 x1 y1 x2 y2 (filled triangle)
//   k 0|1 (draw colour: 0 erases) | t x y size text   (size 1 small, 2 medium, 3 big)
int pInt(const String& s, int& i) {
  while (i < (int)s.length() && s[i] == ' ') i++;
  int sign = 1;
  if (i < (int)s.length() && s[i] == '-') { sign = -1; i++; }
  long v = 0;
  while (i < (int)s.length() && s[i] >= '0' && s[i] <= '9') { v = v * 10 + (s[i] - '0'); if (v > 1000) v = 1000; i++; }
  return sign * (int)v;
}

void drawProg(const String& p) {
  oled.clearBuffer();
  oled.setDrawColor(1);
  int i = 0, n = p.length(), ops = 0;
  while (i < n && ops < 90) {
    while (i < n && (p[i] == ' ' || p[i] == ';')) i++;
    if (i >= n) break;
    String op = "";
    while (i < n && p[i] != ' ' && p[i] != ';') { op += p[i]; i++; }
    ops++;
    int a = 0, b = 0, c = 0, d = 0, e = 0, f = 0;
    if (op == "p")      { a = pInt(p, i); b = pInt(p, i); oled.drawPixel(a, b); }
    else if (op == "l") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); d = pInt(p, i); oled.drawLine(a, b, c, d); }
    else if (op == "h") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); oled.drawHLine(a, b, c); }
    else if (op == "v") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); oled.drawVLine(a, b, c); }
    else if (op == "r") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); d = pInt(p, i); oled.drawFrame(a, b, c, d); }
    else if (op == "R") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); d = pInt(p, i); oled.drawBox(a, b, c, d); }
    else if (op == "o") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); d = pInt(p, i); e = pInt(p, i); oled.drawRFrame(a, b, c, d, e); }
    else if (op == "O") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); d = pInt(p, i); e = pInt(p, i); oled.drawRBox(a, b, c, d, e); }
    else if (op == "c") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); if (c > 0 && c < 64) oled.drawCircle(a, b, c); }
    else if (op == "C") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); if (c > 0 && c < 64) oled.drawDisc(a, b, c); }
    else if (op == "e") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); d = pInt(p, i); if (c > 0 && d > 0 && c < 64 && d < 64) oled.drawEllipse(a, b, c, d); }
    else if (op == "E") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); d = pInt(p, i); if (c > 0 && d > 0 && c < 64 && d < 64) oled.drawFilledEllipse(a, b, c, d); }
    else if (op == "T") { a = pInt(p, i); b = pInt(p, i); c = pInt(p, i); d = pInt(p, i); e = pInt(p, i); f = pInt(p, i); oled.drawTriangle(a, b, c, d, e, f); }
    else if (op == "k") { a = pInt(p, i); oled.setDrawColor(a ? 1 : 0); }
    else if (op == "t") {
      a = pInt(p, i); b = pInt(p, i); c = pInt(p, i);
      if (i < n && p[i] == ' ') i++;
      String text = "";
      while (i < n && p[i] != ';' && text.length() < 21) { if (p[i] >= 32 && p[i] < 127) text += p[i]; i++; }
      oled.setFont(c >= 3 ? u8g2_font_10x20_tr : (c == 2 ? u8g2_font_6x10_tr : u8g2_font_5x7_tr));
      oled.drawStr(a, b, text.c_str());
    } else {
      while (i < n && p[i] != ';') i++;       // an op we do not know: skip it
    }
  }
  oled.setDrawColor(1);
  sendBuf();
}

void try_oled() {
  lockWire();
  Wire.beginTransmission(OLED_ADDR);
  oled_ok = Wire.endTransmission() == 0;      // is the screen there? (U8g2's begin() does not check)
  if (oled_ok) {
    oled.setI2CAddress(OLED_ADDR << 1);
    oled.begin();
  }
  unlockWire();
  faceChanged = true;
}

void updateDisplay() {
  unsigned long now = millis();
  if (haveNew) {                              // a message to show: it takes over the screen for a moment
    haveNew = false;
    String text = pendingText;
    if (oled_ok) {
      overlay = OV_NONE;
      oled.clearBuffer();
      oled.setDrawColor(1);
      oled.setFont(u8g2_font_10x20_tr);       // 10 pixels per character: a 12-character message fits on one line
      oled.drawStr(0, 40, text.c_str());
      sendBuf();
      showingText = true;
      textUntil = now + TEXT_HOLD_MS;
    } else {
      busy = false;                           // no screen: finish at once instead of making Python wait
    }
    return;
  }
  if (!oled_ok) return;
  if (showingText) {
    if ((long)(now - textUntil) >= 0) {
      showingText = false;
      busy = false;
      faceChanged = true;
    }
    return;
  }
  bool moving = gaitBusy || moveActive;
  if (overlay != OV_NONE) {                   // a scene, drawing or picture is on the screen
    if (overlayChanged) {
      overlayChanged = false;
      overlayUntil = overlayDurMs ? now + overlayDurMs : 0;
      overlayFirst = true;
      if (overlay == OV_SCENE) sceneInit(sceneId);
    }
    if (overlayUntil && (long)(now - overlayUntil) >= 0) {
      overlay = OV_NONE;
      faceChanged = true;
    } else {
      if (overlay == OV_SCENE) {
        if (overlayFirst || (!moving && now - lastFrame >= 100)) {
          overlayFirst = false;
          lastFrame = now;
          drawScene(sceneId, now);
        }
      } else if (overlayFirst) {
        overlayFirst = false;
        if (overlay == OV_PROG) {
          drawProg(progText);
        } else {
          oled.clearBuffer();
          oled.setDrawColor(1);
          oled.drawXBM(0, 0, 128, 64, canvas);
          sendBuf();
        }
      }
      return;
    }
  }
  if (faceMode != FACE_IDLE && faceUntil && (long)(now - faceUntil) >= 0) {
    faceMode = FACE_IDLE;
    faceUntil = 0;
    faceChanged = true;
  }
  bool animated = faceMode == FACE_IDLE || faceMode == FACE_THINK || faceMode == FACE_SLEEPY || faceMode == FACE_LOVE ||
                  faceMode == FACE_DIZZY || faceMode == FACE_SAD;      // the others are drawn once
  if (faceChanged || (animated && !moving && now - lastFrame >= 120)) {
    faceChanged = false;
    lastFrame = now;
    drawFace(faceMode, now);
  }
}
#endif

int hexValue(char ch) {
  if (ch >= '0' && ch <= '9') return ch - '0';
  if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
  if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
  return -1;
}

// mode: idle think walk happy refuse sleepy angry love surprised wink dizzy sad cool. secs: how long a mood stays before the
// face goes back to idle (0 = until changed, negative = the default: 2.5 s for happy/refuse, 8 s for the new moods).
// While a scene or drawing is showing, a new mood is remembered but the scene keeps the screen; "think" (a new command) ends it.
bool set_face_for(String mode, int secs) {
#if USE_OLED
  int m = mode == "idle" ? FACE_IDLE : mode == "think" ? FACE_THINK : mode == "walk" ? FACE_WALK :
          mode == "happy" ? FACE_HAPPY : mode == "refuse" ? FACE_REFUSE : mode == "sleepy" ? FACE_SLEEPY :
          mode == "angry" ? FACE_ANGRY : mode == "love" ? FACE_LOVE : mode == "surprised" ? FACE_SURPRISED :
          mode == "wink" ? FACE_WINK : mode == "dizzy" ? FACE_DIZZY : mode == "sad" ? FACE_SAD :
          mode == "cool" ? FACE_COOL : -1;
  if (m < 0) return false;
  unsigned long hold = 0;
  if (m == FACE_IDLE || m == FACE_THINK || m == FACE_WALK) hold = 0;
  else if (secs > 0) hold = (unsigned long)min(secs, 600) * 1000UL;
  else if (secs == 0) hold = 0;
  else hold = (m == FACE_HAPPY || m == FACE_REFUSE) ? 2500 : 8000;
  faceUntil = hold ? millis() + hold : 0;
  faceMode = m;
  if (overlay != OV_NONE) {
    if (m != FACE_THINK) return true;         // the scene keeps the screen; the mood shows when it ends
    overlay = OV_NONE;
  }
  faceChanged = true;
#endif
  return true;
}

bool set_face(String mode) {
  return set_face_for(mode, -1);
}

// scene: matrix stars radar pulse, or "off". secs 1..120 (default 10).
bool set_scene(String name, int secs) {
#if USE_OLED
  if (name == "off") { overlay = OV_NONE; faceChanged = true; return true; }
  int id = name == "matrix" ? SCENE_MATRIX : name == "stars" ? SCENE_STARS : name == "radar" ? SCENE_RADAR :
           name == "pulse" ? SCENE_PULSE : 0;
  if (!id) return false;
  sceneId = id;
  overlayDurMs = (unsigned long)(secs > 0 ? min(secs, 120) : 10) * 1000UL;
  overlay = OV_SCENE;
  overlayChanged = true;
#endif
  return true;
}

// A drawing made of the ops described above (at most 700 characters). Shown for secs seconds (1..120, default 8).
bool draw_prog(String prog, int secs) {
#if USE_OLED
  if (prog.length() > 700) return false;
  progText = prog;
  overlayDurMs = (unsigned long)(secs > 0 ? min(secs, 120) : 8) * 1000UL;
  overlay = OV_PROG;
  overlayChanged = true;
#endif
  return true;
}

// A 128x64 picture arrives in pieces: canvas_set(offset, hex) stores bytes, canvas_show(secs) displays it.
bool canvas_set(int offset, String hex) {
#if USE_OLED
  if (offset < 0 || (hex.length() % 2) != 0 || offset + (int)hex.length() / 2 > 1024) return false;
  for (unsigned i = 0; i + 1 < hex.length(); i += 2) {
    int hi = hexValue(hex[i]), lo = hexValue(hex[i + 1]);
    if (hi < 0 || lo < 0) return false;
    canvas[offset + i / 2] = (uint8_t)((hi << 4) | lo);
  }
#endif
  return true;
}

bool canvas_show(int secs) {
#if USE_OLED
  overlayDurMs = (unsigned long)(secs > 0 ? min(secs, 120) : 10) * 1000UL;
  overlay = OV_CANVAS;
  overlayChanged = true;
#endif
  return true;
}

// I2C bus recovery. A restart or re-flash resets this chip but NOT the OLED / PCA9685 / IMU, which keep their power. If the reset
// lands mid-transfer a device can be left holding SDA low, and then the first Wire call blocks forever: setup() never reaches
// Bridge.begin() and every request from Python times out. Standard fix: while SDA is stuck low, clock SCL (up to 9 pulses) so the
// device finishes its byte, then send a STOP. Pins are driven open-drain style (low = drive, high = release to the pull-ups).
// Wire.begin() re-applies the I2C pin settings afterwards, so it is safe to use these pins as plain GPIO first.
static void i2cBusRecover() {
  pinMode(SDA, INPUT_PULLUP);
  pinMode(SCL, INPUT_PULLUP);
  delayMicroseconds(20);
  for (int i = 0; i < 9 && digitalRead(SDA) == LOW; i++) {
    pinMode(SCL, OUTPUT); digitalWrite(SCL, LOW);  delayMicroseconds(10);
    pinMode(SCL, INPUT_PULLUP);                    delayMicroseconds(10);
  }
  pinMode(SDA, OUTPUT); digitalWrite(SDA, LOW);    delayMicroseconds(10);   // STOP: SDA rises while SCL is high
  pinMode(SCL, INPUT_PULLUP);                      delayMicroseconds(10);
  pinMode(SDA, INPUT_PULLUP);                      delayMicroseconds(10);
}

void setup() {
  i2cBusRecover();
  initGait();
  Wire.begin();
#if USE_OLED
  try_oled();
#else
  matrix.begin();
  matrix.clear();
#endif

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
  Bridge.provide("servo_info", servo_info);
  Bridge.provide("i2c_scan", i2c_scan);
  Bridge.provide("servo_test", servo_test);
  Bridge.provide("set_face", set_face);
  Bridge.provide("set_face_for", set_face_for);
  Bridge.provide("set_scene", set_scene);
  Bridge.provide("draw_prog", draw_prog);
  Bridge.provide("canvas_set", canvas_set);
  Bridge.provide("canvas_show", canvas_show);
  Bridge.provide("set_gait", set_gait);
  Bridge.provide("get_gait", get_gait);
  Bridge.provide("play_keys", play_keys);

#if USE_PCA9685
  pca_ok = pcaInit();
#endif
  try_imu();
}

void loop() {
  gaitTick();

#if USE_OLED
  updateDisplay();
#else
  if (haveNew) {
    haveNew = false;
    String text = pendingText;

    // Matrix: scrolling blocks the loop, so the legs pause while text scrolls.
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
#endif

  static unsigned long last_try = 0;
  if (millis() - last_try > 2000) {
    last_try = millis();
    if (!imu_ok) try_imu();
#if USE_PCA9685
    if (!pca_ok) pca_ok = pcaInit();        // the driver board may be plugged in after boot
#endif
#if USE_OLED
    if (!oled_ok) try_oled();   // the screen may be plugged in after boot
#endif
  }
}
