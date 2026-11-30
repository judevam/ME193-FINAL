"""Reads IMU samples from the sketch and keeps yaw/tilt. Every number the robot reports about
itself comes from here, never from the language model.

Yaw is the gyro's z rate integrated since power-on, so it is relative and slowly drifts.
Tilt comes from gravity (accelerometer) and assumes z points up when the robot is level.
"""
import math
import threading
import time

from arduino.app_utils import Bridge

RATE_HZ = 100
ACCEL_COUNTS_PER_G = 4096.0   # +-8 g range
GYRO_COUNTS_PER_DPS = 32.8    # +-1000 dps range
FRESH_SECONDS = 2.0


class Imu:
    def __init__(self):
        self._lock = threading.Lock()
        self._yaw = 0.0
        self._accel = None            # (ax, ay, az) in g, average of the latest batch
        self._last_sample = 0.0
        self.overflows = 0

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
        yaw_step = 0.0
        sums = [0.0, 0.0, 0.0]
        for ax, ay, az, gx, gy, gz in rows:
            yaw_step += (int(gz) / GYRO_COUNTS_PER_DPS) / RATE_HZ
            sums[0] += int(ax); sums[1] += int(ay); sums[2] += int(az)
        n = len(rows)
        with self._lock:
            self._yaw = (self._yaw + yaw_step + 180.0) % 360.0 - 180.0
            self._accel = tuple(s / n / ACCEL_COUNTS_PER_G for s in sums)
            self._last_sample = time.time()
        return n

    def working(self):
        return self._accel is not None and time.time() - self._last_sample < FRESH_SECONDS

    def yaw_degrees(self):
        with self._lock:
            return self._yaw

    def tilt_degrees(self):
        """(pitch, roll) in degrees from gravity."""
        with self._lock:
            ax, ay, az = self._accel
        roll = math.degrees(math.atan2(ay, az))
        pitch = math.degrees(math.atan2(-ax, math.hypot(ay, az)))
        return pitch, roll


imu = Imu()
