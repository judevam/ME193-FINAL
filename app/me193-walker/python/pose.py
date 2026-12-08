"""Where CLARS thinks it is: dead reckoning from its own step count and the gyro. No camera, no wheels, no encoders, so this is an
ESTIMATE that drifts (steps are not all the same length and the gyro slowly wanders). It is meant for a map, not for navigation you trust.

  x, y      position in STEPS from where it started (the map page multiplies by a step length you measure)
  heading   degrees, counter-clockwise (left turn) positive, 0 = the way it faced when the map was reset; from the gyro yaw
  Walking forward N steps moves it N steps along its heading, walking back moves it the other way; turning on the spot only changes heading.
The map page (tools/map.html) receives snapshots on the pose topic and draws the trail."""
import math
import threading

from imu import imu


def wrap(angle):
    return (angle + 180.0) % 360.0 - 180.0


class Pose:
    def __init__(self):
        self.lock = threading.Lock()
        self.x = self.y = 0.0
        self.yaw_ref = None            # gyro yaw at the moment the map was reset
        self.heading = 0.0
        self.moving = False
        self.what = "idle"
        self.dir = 0                   # +1 walking forward, -1 walking back, 0 turning or a gesture
        self.total = 0                 # steps in the current motion
        self.done = 0                  # steps of it counted so far
        self.path = 0.0                # steps walked since the reset, however it went
        self.imu_ok = False

    def read_heading(self):
        """Refresh the heading from the gyro (cheap: reads the latest value the IMU thread already has)."""
        if imu.working():
            yaw = imu.yaw_degrees()
            with self.lock:
                if self.yaw_ref is None:
                    self.yaw_ref = yaw
                self.heading = wrap(yaw - self.yaw_ref)
                self.imu_ok = True
        else:
            self.imu_ok = False

    def reset(self):
        with self.lock:
            self.x = self.y = self.path = 0.0
            self.yaw_ref = imu.yaw_degrees() if imu.working() else None
            self.heading = 0.0

    # ---- a motion starts, makes progress, ends
    def start(self, kind, steps):
        """kind: walk | back | left | right (the skill names)."""
        with self.lock:
            self.moving, self.dir = True, {"walk": 1, "back": -1}.get(kind, 0)
            self.what = {"walk": f"walking forward {steps}", "back": f"walking back {steps}",
                         "left": f"turning left {steps}", "right": f"turning right {steps}"}.get(kind, kind)
            self.total, self.done = int(steps), 0

    def begin_other(self, label):
        with self.lock:
            self.moving, self.dir, self.what, self.total, self.done = True, 0, label, 0, 0

    def update(self, left):
        """`left` = steps the sketch says are still to go; counts the ones finished since the last call."""
        self.read_heading()
        with self.lock:
            done = max(0, min(self.total, self.total - int(left)))
            while self.done < done:
                self.done += 1
                if self.dir:
                    h = math.radians(self.heading)
                    self.x += self.dir * -math.sin(h)
                    self.y += self.dir * math.cos(h)
                    self.path += 1

    def finish(self, outcome):
        """The motion ended. A clean finish counts any step the progress polling missed; a stop or a fall keeps what was seen."""
        if outcome == "ok" and self.total:
            self.update(0)
        self.read_heading()
        with self.lock:
            self.moving, self.dir, self.what, self.total, self.done = False, 0, "idle", 0, 0

    def snapshot(self):
        with self.lock:
            return {"x": round(self.x, 2), "y": round(self.y, 2), "h": round(self.heading, 1), "mv": 1 if self.moving else 0,
                    "what": self.what, "path": round(self.path, 1), "imu": self.imu_ok}


POSE = Pose()
