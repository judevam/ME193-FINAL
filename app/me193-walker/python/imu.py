"""Reads IMU samples from the sketch and keeps yaw/tilt. Every number the robot reports about
itself comes from here, never from the language model.

Yaw is the gyro's z rate integrated since power-on, so it is relative and slowly drifts.
Tilt comes from gravity (accelerometer). The IMU can be mounted in any orientation: `set_level()` is run once with the
robot standing in its normal pose, finds which way is "up" for the sensor, and every reading after that (tilt, yaw rate)
is rotated into the robot's own frame. The rotation is saved in imu_level.json next to this file.
"""
import json
import math
import threading
import time
from pathlib import Path

from arduino.app_utils import Bridge

RATE_HZ = 100
ACCEL_COUNTS_PER_G = 4096.0   # +-8 g range
GYRO_COUNTS_PER_DPS = 32.8    # +-1000 dps range
FRESH_SECONDS = 2.0
LEVEL_FILE = Path(__file__).parent / "imu_level.json"
IDENTITY = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def rotation_to_up(g):
    """Rotation matrix that turns the unit vector g (the sensor's own idea of 'up') into (0, 0, 1)."""
    gx, gy, gz = g
    vx, vy, vz = gy, -gx, 0.0                    # g x z
    c = gz
    if c < -0.999999:                            # exactly upside down: turn 180 degrees about x
        return ((1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, -1.0))
    k = ((0.0, -vz, vy), (vz, 0.0, -vx), (-vy, vx, 0.0))
    k2 = tuple(tuple(sum(k[i][m] * k[m][j] for m in range(3)) for j in range(3)) for i in range(3))
    return tuple(tuple((1.0 if i == j else 0.0) + k[i][j] + k2[i][j] / (1.0 + c) for j in range(3)) for i in range(3))


def apply(r, v):
    return (r[0][0] * v[0] + r[0][1] * v[1] + r[0][2] * v[2],
            r[1][0] * v[0] + r[1][1] * v[1] + r[1][2] * v[2],
            r[2][0] * v[0] + r[2][1] * v[1] + r[2][2] * v[2])


class Imu:
    def __init__(self):
        self._lock = threading.Lock()
        self._yaw = 0.0
        self._accel = None            # (ax, ay, az) in g in the robot's frame, average of the latest batch
        self._raw = None              # the same, as the sensor sees it (used only to find the level pose)
        self._last_sample = 0.0
        self._activity = (0.0, 0.0)   # (biggest deviation of total acceleration from 1 g, biggest gyro rate in deg/s), latest batch
        self._rot = IDENTITY
        self.level_is_set = False
        self.overflows = 0
        try:
            data = json.loads(LEVEL_FILE.read_text())
            self._rot = tuple(tuple(float(x) for x in row) for row in data["rotation"])
            self.level_is_set = True
        except Exception:
            pass

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        last_report = 0.0
        total = 0
        error = None
        while True:
            try:
                for _ in range(3):  # drain quickly if a backlog built up
                    n = self._ingest(Bridge.call("read_samples"))
                    total += n
                    if n < 40:
                        break
            except Exception as exc:
                error = repr(exc)
            if time.time() - last_report > 5 and total < 1000:  # debug output, only at startup
                last_report = time.time()
                print(f"imu: {total} samples so far, last error: {error}", flush=True)
            time.sleep(0.25)

    def _ingest(self, text):
        head, _, body = str(text).partition("|")
        if head == "E" or not body:
            return 0
        if head == "1":
            self.overflows += 1
        rows = [r.split(",") for r in body.split(";") if r]
        rot = self._rot
        yaw_step = 0.0
        sums, raw = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
        dev, gyro = 0.0, 0.0
        for ax, ay, az, gx, gy, gz in rows:
            a = (int(ax), int(ay), int(az))
            g = (int(gx), int(gy), int(gz))
            yaw_step += (apply(rot, g)[2] / GYRO_COUNTS_PER_DPS) / RATE_HZ      # turning about the robot's own vertical axis
            ar = apply(rot, a)
            for i in range(3):
                sums[i] += ar[i]
                raw[i] += a[i]
            dev = max(dev, abs(math.sqrt(a[0] ** 2 + a[1] ** 2 + a[2] ** 2) / ACCEL_COUNTS_PER_G - 1.0))
            gyro = max(gyro, math.sqrt(g[0] ** 2 + g[1] ** 2 + g[2] ** 2) / GYRO_COUNTS_PER_DPS)
        n = len(rows)
        with self._lock:
            self._activity = (dev, gyro)
            self._yaw = (self._yaw + yaw_step + 180.0) % 360.0 - 180.0
            self._accel = tuple(s / n / ACCEL_COUNTS_PER_G for s in sums)
            self._raw = tuple(s / n / ACCEL_COUNTS_PER_G for s in raw)
            self._last_sample = time.time()
        return n

    def working(self):
        return self._accel is not None and time.time() - self._last_sample < FRESH_SECONDS

    def yaw_degrees(self):
        with self._lock:
            return self._yaw

    def activity(self):
        """(dev_g, gyro_dps): how hard the robot is being moved right now. Near (0.02, 3) when it sits still."""
        with self._lock:
            return self._activity

    def tilt_degrees(self):
        """(pitch, roll) in degrees from gravity, in the robot's own frame."""
        with self._lock:
            ax, ay, az = self._accel
        roll = math.degrees(math.atan2(ay, az))
        pitch = math.degrees(math.atan2(-ax, math.hypot(ay, az)))
        return pitch, roll

    # ------------------------------------------------------------------ mounting orientation
    def set_level(self):
        """Call with the robot standing in its normal pose, holding still. Learns which way is up for the sensor.
        Returns (pitch, roll) the sensor read before the correction, as text for the user. Raises ValueError if the
        robot was moving or the reading is not gravity."""
        if not self.working():
            raise ValueError("the IMU is not responding")
        readings = []
        for _ in range(6):
            with self._lock:
                readings.append(self._raw)
            time.sleep(0.25)
        mean = [sum(r[i] for r in readings) / len(readings) for i in range(3)]
        size = math.sqrt(sum(m * m for m in mean))
        spread = max(abs(r[i] - mean[i]) for r in readings for i in range(3))
        if not 0.8 < size < 1.2 or spread > 0.06:
            raise ValueError("hold the robot still in its normal standing pose and try again")
        before = (math.degrees(math.atan2(-mean[0], math.hypot(mean[1], mean[2]))), math.degrees(math.atan2(mean[1], mean[2])))
        rot = rotation_to_up(tuple(m / size for m in mean))
        with self._lock:
            self._rot = rot
        self.level_is_set = True
        saved = True
        try:
            LEVEL_FILE.write_text(json.dumps({"rotation": [list(r) for r in rot]}) + "\n")
        except Exception:
            saved = False
        time.sleep(0.6)                                  # let a fresh batch arrive in the new frame
        return before, saved

    def reset_level(self):
        with self._lock:
            self._rot = IDENTITY
        self.level_is_set = False
        try:
            LEVEL_FILE.unlink()
        except Exception:
            pass


imu = Imu()
