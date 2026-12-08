"""Can CLARS right itself? A Q-table learner that tries leg poses while the robot lies on the floor and the IMU says what happened.

  state    the body's orientation, from the IMU: upright, leaning (forward / back / either side), face down, on its back, on its side
           (9 states; "tilt" below = the angle between the body's up direction and the vertical, 0 = upright, 90 = lying flat)
  action   one pose of the four servos (13 of them: legs planted, one leg planted, swung forward or back, twisted, or "relax" = servos off
           for a moment so gravity can do something). Each pose is reached slowly, held half a second, then the IMU is read.
  reward   how much the tilt went down (a small cost per try, and a bonus for reaching upright)
  episode  up to a few poses in a row from a fallen start; if it gets upright it also tries to stand on its legs
  VERDICT  after enough tries the table is read back honestly: found a way / can move itself but not right itself / no evidence it can.
           "No evidence" means: it tried these poses from this orientation this many times and nothing moved the body. It does not prove
           that no sequence exists, only that these poses do not do it.

SAFETY (this drives the servos while the robot is tilted, so it is stricter than walking):
  * The robot must lie on a soft surface (carpet, a towel), on the floor, with a hand nearby. The IMU level must have been set.
  * The tilt guard is off for these moves (it would turn the servos off at 45 degrees, which is the whole point here), but the sketch still
    enforces each servo's limits, a speed limit and a 30 s watchdog. Every pose is held at most half a second, the servos go limp
    between attempts to cool down, and STOP returns the legs to rest at once.
  * At most `max_total` poses per session. Nothing is saved to tuning.json; only the table (tools/qtables/getup_*.json).
"""
import json
import math
import random
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAVE_DIR = HERE / "qtables"

STATES = ["upright", "leaning forward", "leaning back", "leaning to +roll side", "leaning to -roll side",
          "face down", "on its back", "on its side (+roll)", "on its side (-roll)"]
UPRIGHT, FALLEN = 0, (5, 6, 7, 8)
REST = [94, 140, 55, 95]            # swing L, lift L, lift R, swing R: legs raised, body on its skids

# name, the four servo angles (None = leave that servo), what it is for
ACTIONS = [
    ("rest",               [94, 140, 55, 95],    "legs raised"),
    ("plant both",         [94, 100, 105, 95],   "push the body up with both legs"),
    ("plant + reach",      [124, 100, 105, 65],  "planted, legs forward"),
    ("plant + push back",  [70, 100, 105, 119],  "planted, legs sweeping back"),
    ("left leg down",      [None, 100, 55, None], "tilt towards one side"),
    ("right leg down",     [None, 140, 105, None], "tilt towards the other side"),
    ("left down + back",   [70, 100, 55, None],  "one leg planted and swept back"),
    ("right down + back",  [None, 140, 105, 119], "the other leg"),
    ("swing out",          [124, 140, 55, 65],   "legs raised, swung forward"),
    ("swing back",         [70, 140, 55, 119],   "legs raised, swung back"),
    ("twist +",            [124, 140, 55, 119],  "legs swung opposite ways"),
    ("twist -",            [70, 140, 55, 65],    "legs swung the other way"),
    ("relax",              None,                 "servos off for a moment: let gravity act"),
]
RELAX = len(ACTIONS) - 1
TRANSIT_MS, HOLD_MS = 900, 500


def spec_for(angles):
    """The keyframe text the sketch plays: go there slowly, hold half a second, stay (no automatic return to rest)."""
    a = ",".join("-" if v is None else str(int(v)) for v in angles)
    return f"1|0|{TRANSIT_MS}:{a};{HOLD_MS}:{a}"


def tilt_angle(pitch, roll):
    """Degrees between the body's up direction and the vertical (0 upright, 90 on its side or face down, 180 upside down)."""
    c = math.cos(math.radians(pitch)) * math.cos(math.radians(roll))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def classify(pitch, roll):
    """(state number, tilt) from the IMU's pitch and roll in the robot's own frame (the IMU level must be set)."""
    theta = tilt_angle(pitch, roll)
    if theta < 20:
        return 0, theta
    side_is_pitch = abs(pitch) >= abs(roll)
    if theta < 60:
        return (1 if pitch < 0 else 2) if side_is_pitch else (3 if roll > 0 else 4), theta
    return (5 if pitch < 0 else 6) if side_is_pitch else (7 if roll > 0 else 8), theta


def verdict(history, fallen_states=FALLEN):
    """Read the evidence back, in plain words. history = list of tries: {s, a, s2, theta, theta2, ...}."""
    moves = [h for h in history if h["s"] != UPRIGHT]
    from_fallen = [h for h in moves if h["s"] in fallen_states or h["theta"] >= 60]
    wins = [h for h in history if h["s2"] == UPRIGHT and h["s"] != UPRIGHT]
    best_drop = max([h["theta"] - h["theta2"] for h in moves] or [0])
    stood = sum(1 for h in history if h.get("stood"))
    if wins:
        by = {}
        for h in wins:
            by[(h["s"], h["a"])] = by.get((h["s"], h["a"]), 0) + 1
        (s, a), n = max(by.items(), key=lambda kv: kv[1])
        return {"level": "yes", "title": "YES: it found a way up",
                "text": f"It reached upright {len(wins)} time(s) in {len(history)} tries. Most reliable: from '{STATES[s]}' the pose '{ACTIONS[a][0]}' "
                        f"({n} time{'s' if n != 1 else ''})." + (f" It then stood on its legs {stood} time(s)." if stood else " It has not yet held a stand on its legs.")}
    if len(history) < 25:
        return {"level": "wait", "title": "NOT ENOUGH DATA YET",
                "text": f"{len(history)} tries so far. Let it make at least 25 before reading anything into the table (60+ is better)."}
    if best_drop >= 15:
        return {"level": "partial", "title": "PARTLY: it can move its body, but has not righted it",
                "text": f"It reduced its tilt by up to {best_drop:.0f} degrees in a single pose, so the legs do change its orientation, but in {len(history)} tries it never reached upright. "
                        "More tries (or a different pose set) might still find a way."}
    return {"level": "no", "title": "NO EVIDENCE that these poses can right it",
            "text": f"In {len(from_fallen)} tries from a fallen orientation the biggest drop in tilt was {best_drop:.0f} degrees, and it never got upright. "
                    "Either the legs cannot push the body over from there, or it needs a different kind of motion. This is evidence about these 13 poses, not a proof for every possible motion."}


class GetUpLearner:
    def __init__(self, make_robot, emit):
        self.make_robot, self.emit = make_robot, emit
        self.lock = threading.Lock()
        self.stop_evt, self.ready_evt = threading.Event(), threading.Event()
        self.rng = random.Random()
        self.running = self.waiting = False
        self.message = "idle"
        self.params = {"starts": list(FALLEN), "attempts": 10, "max_actions": 5, "alpha": 0.4, "gamma": 0.8, "eps_start": 0.7,
                       "eps_decay": 0.97, "eps_min": 0.15, "max_total": 80, "mode": "robot"}
        self.clear()

    # ---------------------------------------------------------------- state
    def clear(self):
        if self.running:
            raise ValueError("stop the learner first")
        n, m = len(STATES), len(ACTIONS)
        self.Q = [[0.0] * m for _ in range(n)]
        self.V = [[0] * m for _ in range(n)]
        self.history, self.attempts, self.total, self.stands = [], 0, 0, 0
        self.eps = self.params["eps_start"]
        self.now = {"s": None, "theta": None, "pitch": None, "roll": None}
        self.best_theta = None

    def snapshot(self):
        with self.lock:
            return {"running": self.running, "waiting": self.waiting, "message": self.message, "params": self.params, "states": STATES,
                    "actions": [a[0] for a in ACTIONS], "notes": [a[2] for a in ACTIONS], "Q": self.Q, "visits": self.V, "history": self.history[-300:],
                    "attempts": self.attempts, "total": self.total, "stands": self.stands, "eps": self.eps, "now": self.now,
                    "verdict": verdict(self.history), "time": time.time()}

    def _event(self, kind, **extra):
        self.emit({"type": kind, **extra, "snapshot": self.snapshot()})

    def _say(self, text):
        with self.lock:
            self.message = text
        self._event("status", text=text)

    # ---------------------------------------------------------------- control
    def start(self, raw):
        if self.running:
            raise ValueError("already running")
        p = dict(self.params)
        for k, (lo, hi) in {"attempts": (1, 60), "max_actions": (1, 8), "alpha": (0.05, 1.0), "gamma": (0.0, 0.99), "eps_start": (0.0, 1.0),
                            "eps_decay": (0.8, 1.0), "eps_min": (0.0, 0.5), "max_total": (5, 150)}.items():
            if k in (raw or {}):
                p[k] = type(self.params[k])(max(lo, min(hi, float(raw[k]))))
        starts = [int(s) for s in (raw or {}).get("starts", p["starts"]) if int(s) in FALLEN]
        if not starts:
            raise ValueError("choose at least one fallen orientation to start from")
        p["starts"] = starts
        p["mode"] = raw.get("mode", p["mode"]) if raw and raw.get("mode") in ("robot", "simulator") else p["mode"]
        self.params = p
        self.stop_evt.clear()
        self.ready_evt.clear()
        self.running, self.waiting = True, False
        threading.Thread(target=self._guard, daemon=True).start()

    def stop(self):
        self.stop_evt.set()
        self.ready_evt.set()

    def ready(self):
        if self.waiting:
            self.ready_evt.set()

    # ---------------------------------------------------------------- the loop
    def _guard(self):
        robot = None
        try:
            robot = self.make_robot(self.params["mode"])
            self._run(robot)
        except _Stopped:
            self._say("stopped")
        except Exception as exc:
            self._say(f"error: {exc}")
        finally:
            try:
                if robot:
                    robot.stop()
                    robot.limp()
            except Exception:
                pass
            self.running = self.waiting = False
            self._event("finished")

    def _check(self):
        if self.stop_evt.is_set():
            raise _Stopped()

    def _wait_user(self, text):
        self.waiting = True
        self._say(text)
        self._event("waiting", text=text)
        self.ready_evt.clear()
        while not self.ready_evt.wait(0.3):
            self._check()
        self.waiting = False
        self._check()
        self._say("running")

    def _look(self, robot, settle=0.8):
        time.sleep(0 if getattr(robot, "fast", False) else settle)
        self._check()
        pitch, roll = robot.read_tilt()
        s, theta = classify(pitch, roll)
        with self.lock:
            self.now = {"s": s, "theta": round(theta, 1), "pitch": round(pitch, 1), "roll": round(roll, 1)}
            if self.best_theta is None or theta < self.best_theta:
                self.best_theta = theta
        return s, theta

    def _pose(self, robot, a):
        name, angles, _ = ACTIONS[a]
        if angles is None:
            robot.limp()
            time.sleep(0 if getattr(robot, "fast", False) else 1.5)
        else:
            outcome = robot.pose(spec_for(angles))
            if outcome not in ("done", "ok"):
                raise RuntimeError(f"the pose '{name}' did not finish ({outcome})")

    def _run(self, robot):
        p = self.params
        robot.check()
        self._say("running")
        s, theta = self._look(robot, 0.2)
        for _ in range(p["attempts"]):
            self._check()
            if self.total >= p["max_total"]:
                self._say(f"reached the limit of {p['max_total']} poses for this session")
                break
            if getattr(robot, "auto_reset", None):                              # a simulated body lays itself down again, in a random start
                robot.auto_reset(self.rng.choice(p["starts"]))
                s, theta = self._look(robot, 0)
            while s not in p["starts"]:                    # a fallen start is needed: ask for one
                self._wait_user("Lay CLARS down on a soft surface in one of: " + ", ".join(STATES[i] for i in p["starts"]) +
                                f". It is now '{STATES[s]}'. Then press READY.")
                s, theta = self._look(robot, 0.3)
            self.attempts += 1
            self._event("attempt", n=self.attempts, start=s)
            for step in range(p["max_actions"]):
                self._check()
                a = self._choose(s)
                s0, th0 = s, theta
                self._pose(robot, a)
                s, theta = self._look(robot)
                reward = max(-15.0, min(15.0, (th0 - theta) / 10.0 - 0.3 + (10.0 if s == UPRIGHT else 0.0)))
                target = 0.0 if s == UPRIGHT else max(self.Q[s])
                with self.lock:
                    self.Q[s0][a] += p["alpha"] * (reward + p["gamma"] * target - self.Q[s0][a])
                    self.V[s0][a] += 1
                    item = {"n": self.total + 1, "attempt": self.attempts, "s": s0, "a": a, "s2": s, "theta": round(th0, 1), "theta2": round(theta, 1),
                            "reward": round(reward, 2), "pitch": self.now["pitch"], "roll": self.now["roll"]}
                    self.history.append(item)
                    self.total += 1
                self.eps = max(p["eps_min"], self.eps * p["eps_decay"])
                if s == UPRIGHT:                           # righted: can it stand on its legs?
                    self._pose(robot, 1)
                    s_stand, th_stand = self._look(robot)
                    item["stood"] = s_stand == UPRIGHT
                    self.stands += 1 if item["stood"] else 0
                    self._pose(robot, 0)
                    s, theta = self._look(robot, 0.5)
                self._event("try", item=item)
                if s == UPRIGHT or self.total >= p["max_total"]:
                    break
            robot.limp()                                    # let the servos cool between attempts
            time.sleep(0 if getattr(robot, "fast", False) else 1.0)
            s, theta = self._look(robot, 0.5)
        self._say("done")

    def _choose(self, s):
        """Epsilon-greedy, but exploring is systematic: it picks among the poses tried LEAST so far from this orientation, so every pose gets a
        go before any is repeated (random picks would take far longer to cover 13 poses from 8 orientations, and each try costs real time)."""
        if self.rng.random() < self.eps:
            fewest = min(self.V[s])
            return self.rng.choice([i for i, n in enumerate(self.V[s]) if n == fewest])
        top = max(self.Q[s])
        return self.rng.choice([i for i, v in enumerate(self.Q[s]) if v >= top - 1e-9])

    # ---------------------------------------------------------------- saving
    def save(self):
        with self.lock:
            data = {"version": 1, "saved": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": "getup", "params": self.params, "states": STATES,
                    "actions": [a[0] for a in ACTIONS], "Q": self.Q, "visits": self.V, "history": self.history, "total": self.total,
                    "attempts": self.attempts, "stands": self.stands, "verdict": verdict(self.history)}
        SAVE_DIR.mkdir(exist_ok=True)
        path = SAVE_DIR / f"getup_{time.strftime('%Y%m%d-%H%M%S')}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path


class _Stopped(Exception):
    pass


# ---------------------------------------------------------------------------------------------------- a toy body for testing
class SimBody:
    """A made-up robot lying on the floor, to try the learner and the page with no hardware. Its 'physics' is a table of how likely each
    pose is to move it from one orientation to another; the learner does not see it. (Real behaviour is whatever the real robot does.)"""
    ORIENT = {0: (0.0, 0.0), 1: (-35.0, 2.0), 2: (35.0, 0.0), 3: (2.0, 35.0), 4: (2.0, -35.0), 5: (-85.0, 3.0), 6: (85.0, 0.0), 7: (3.0, 85.0), 8: (3.0, -85.0)}
    RULES = {  # (state, pose name) -> [(probability, next state)]
        (5, "plant both"): [(0.35, 1)], (1, "plant + push back"): [(0.5, 0)], (1, "plant both"): [(0.25, 0)],
        (6, "plant + reach"): [(0.3, 2)], (2, "plant both"): [(0.45, 0)],
        (7, "right down + back"): [(0.3, 3)], (3, "left leg down"): [(0.4, 0)],
        (8, "left down + back"): [(0.25, 4)], (4, "right leg down"): [(0.4, 0)],
    }

    fast = True                                              # no waiting around: it is not a real body

    def auto_reset(self, state):
        self.state = state

    def __init__(self, seed=None, state=5, rules=None):
        self.rng, self.state = random.Random(seed), state
        self.rules = self.RULES if rules is None else rules
        self.by_spec = {spec_for(a[1]): a[0] for a in ACTIONS if a[1]}

    def check(self):
        pass

    def read_tilt(self):
        p, r = self.ORIENT[self.state]
        return p + self.rng.uniform(-2, 2), r + self.rng.uniform(-2, 2)

    def pose(self, spec):
        name = self.by_spec.get(spec)
        roll = self.rng.random()
        acc = 0.0
        for prob, nxt in self.rules.get((self.state, name), []):
            acc += prob
            if roll < acc:
                self.state = nxt
                break
        return "done"

    def limp(self):
        pass

    def stop(self):
        pass
