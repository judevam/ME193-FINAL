"""Q-learning for the walker, run from mission control (the page is /qlearn). One try = walk a few steps, read the IMU,
walk back. The learner keeps a small table, Q[state][action], that you can watch change and save.

  state   what the last try looked like: yaw drift (veers one way / straight / the other way) x tilt (calm / rocking)  -> 6 states
  action  one small change to the gait: reach +-, push +-, trim L +-, trim R +-, or hold                                   -> 9 actions
  reward  how much the score improved because of that change (a fall is very negative, capped at -50)
  update  Q[s][a] += alpha * (reward + gamma * max Q[s'] - Q[s][a]);  epsilon-greedy: explore at first, then exploit

It reuses the scoring and the helper functions in self_tune.py. The gait numbers can only move inside a small trust region
around where they started (radius, plus a hard cap on push, because a big push-back tips the robot forward).
Nothing is written to tuning.json unless you ask. Saved tables go in tools/qtables/ and can be loaded to keep learning.
"""
import json
import random
import threading
import time
from pathlib import Path

import self_tune as st

HERE = Path(__file__).resolve().parent
SAVE_DIR = HERE / "qtables"
VERSION = 1

DEFAULTS = {"kind": "fwd", "trials": 40, "steps": 2, "alpha": 0.3, "gamma": 0.5, "eps_start": 0.6, "eps_decay": 0.95,
            "eps_min": 0.1, "qstep": 2, "radius": 6, "max_push": 10, "mode": "robot"}
RANGES = {"trials": (1, 200), "steps": (1, 5), "alpha": (0.01, 1.0), "gamma": (0.0, 0.99), "eps_start": (0.0, 1.0),
          "eps_decay": (0.8, 1.0), "eps_min": (0.0, 0.5), "qstep": (1, 5), "radius": (1, 12), "max_push": (0, 20)}
KINDS = ("fwd", "back")        # straight walking; turning needs a reference direction, so it stays in self_tune.py


class Stopped(Exception):
    pass


def check_params(raw):
    """Validated, clamped hyper-parameters. Raises ValueError for anything that is not a sensible value."""
    p = dict(DEFAULTS)
    for key, value in (raw or {}).items():
        if key not in DEFAULTS:
            continue
        if key == "kind":
            if value not in KINDS:
                raise ValueError("kind must be fwd or back")
            p[key] = value
        elif key == "mode":
            if value not in ("robot", "simulated"):
                raise ValueError("mode must be robot or simulated")
            p[key] = value
        else:
            lo, hi = RANGES[key]
            try:
                v = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a number")
            p[key] = type(DEFAULTS[key])(max(lo, min(hi, v)))
    start = (raw or {}).get("start")
    if start is not None:
        p["start"] = st.clamp({f: float(start[f]) for f in st.FIELDS})
    return p


class QLearner:
    def __init__(self, make_robot, emit):
        self.make_robot = make_robot           # mode -> an object with check/set_gait/trial/move/stop/off
        self.emit = emit                       # emit(dict): sent to the page
        self.lock = threading.Lock()
        self.stop_evt = threading.Event()
        self.resume_evt = threading.Event()
        self.thread = None
        self.running = False
        self.waiting = False
        self.message = "idle"
        self.rng = random.Random()
        self.params = dict(DEFAULTS)
        self.clear()

    # ------------------------------------------------------------------ the table
    def clear(self):
        if self.running:
            raise ValueError("stop the learning first")
        names = st.STRAIGHT_STATES
        self.names = list(names)
        self.Q = [[0.0] * len(st.ACTIONS) for _ in names]
        self.visits = [[0] * len(st.ACTIONS) for _ in names]
        self.history = []
        self.seen = {}                          # params tuple -> scores of gaits that did not fall
        self.seen_state = {}                    # params tuple -> the state that gait produced
        self.best = None
        self.state = None
        self.last_action = None
        self.eps = self.params["eps_start"]
        self.tries = 0
        self.target = 0

    def snapshot(self):
        with self.lock:
            return {"running": self.running, "waiting": self.waiting, "message": self.message, "params": self.params,
                    "states": self.names, "actions": [a[0] for a in st.ACTIONS], "Q": self.Q, "visits": self.visits,
                    "history": self.history, "best": self.best, "state": self.state, "action": self.last_action,
                    "eps": self.eps, "tries": self.tries, "target": self.target, "now": time.time(), "tuning_start": st.load_start(),
                    "visited": [{"params": dict(zip(st.FIELDS, k)), "mean": sum(v) / len(v), "n": len(v)} for k, v in self.seen.items()]}

    def _event(self, kind, **extra):
        self.emit({"type": kind, **extra, "snapshot": self.snapshot() if kind != "try" else None})

    def _say(self, text):
        with self.lock:
            self.message = text
        self._event("status", text=text)

    # ------------------------------------------------------------------ control
    def start(self, raw):
        if self.running:
            raise ValueError("already running")
        params = check_params(raw)
        if params["kind"] != self.params["kind"]:
            self.params = params
            self.clear()
        self.params = params
        if not self.history:
            self.eps = params["eps_start"]
        self.target = self.tries + params["trials"]
        self.stop_evt.clear()
        self.resume_evt.clear()
        self.running = True
        self.waiting = False
        self.thread = threading.Thread(target=self._guard, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_evt.set()
        self.resume_evt.set()

    def resume(self):
        if self.waiting:
            self.resume_evt.set()

    # ------------------------------------------------------------------ the learning loop
    def _guard(self):
        robot = None
        try:
            robot = self.make_robot(self.params["mode"])
            self._run(robot)
        except Stopped:
            self._say("stopped")
        except Exception as exc:
            self._say(f"error: {exc}")
        finally:
            try:
                if robot:
                    robot.stop()
                    robot.off()
            except Exception:
                pass
            self.running = False
            self.waiting = False
            self._event("finished")

    def _check_stop(self):
        if self.stop_evt.is_set():
            raise Stopped()

    def _wait_for_user(self, why):
        self.waiting = True
        self._say(why)
        self._event("waiting", text=why)
        self.resume_evt.clear()
        while not self.resume_evt.wait(0.3):
            self._check_stop()
        self.waiting = False
        self._check_stop()
        self._say("running")

    def _run(self, robot):
        p = self.params
        kind, steps = p["kind"], p["steps"]
        robot.check()
        start = dict(p.get("start") or st.load_start()[kind])
        # trust region: never wander more than `radius` degrees from where it started, and never push harder than max_push
        bounds = {f: (max(st.BOUNDS[f][0], start[f] - p["radius"]), min(st.BOUNDS[f][1], start[f] + p["radius"])) for f in st.FIELDS}
        bounds["push"] = (bounds["push"][0], min(bounds["push"][1], p["max_push"]))
        start = st.clamp(start, bounds)
        self.bounds = bounds
        falls = 0

        def attempt(params, label):
            nonlocal falls
            self._check_stop()
            robot.set_gait(kind, params)
            res = robot.trial(kind, steps)
            self._check_stop()
            s = st.score(kind, params, res, steps, 1, 0.0)
            if res["outcome"] == "ok":
                robot.move(st.OPPOSITE[kind], steps)         # walk back to where it started
                key = tuple(params[f] for f in st.FIELDS)
                self.seen.setdefault(key, []).append(s)
                self.seen_state[key] = st.q_state(kind, res, steps, 1, 0.0)
            else:                                            # never drive a robot that is on its face
                falls += 1
            return s, res, st.q_state(kind, res, steps, 1, 0.0)

        def mean(key):
            return sum(self.seen[key]) / len(self.seen[key])

        def best_key():
            return max(self.seen, key=mean)

        self._say("measuring the starting gait")
        cur = dict(start)
        s, res, state = attempt(cur, "start")
        if res["outcome"] != "ok":
            raise RuntimeError("the starting gait already falls over: lower its push in tuning.json (or here) and try again")
        self.state = state
        if not self.history:                               # a continued run does not log (or recount) its baseline measurement
            self._record(0, cur, res, s, 0.0, state, None, False, state, kind)
        self._say("running")

        target = self.target
        while self.tries < target:
            self._check_stop()
            if falls >= 4:
                self._say("four falls: stopping")
                break
            action, explored = self._choose(state, cur, bounds)
            cand = st.q_apply(cur, action, p["qstep"], bounds)
            s2, res2, state2 = attempt(cand, "try")
            reward = max(-50.0, min(50.0, s2 - s))
            old = self.Q[state][action]
            with self.lock:
                self.Q[state][action] += p["alpha"] * (reward + p["gamma"] * max(self.Q[state2]) - old)
                self.visits[state][action] += 1
            self._record(self.tries + 1, cand, res2, s2, reward, state, action, explored, state2, kind)
            if res2["outcome"] == "ok":
                cur, s, state = cand, s2, state2
            else:
                self._wait_for_user("It fell or was stopped by the tilt guard. Stand it up in a clear spot, then press Continue.")
                key = best_key() if self.seen else None
                cur = dict(zip(st.FIELDS, key)) if key else dict(start)
                s, state = (mean(key), self.seen_state.get(key, 2)) if key else (s, 2)
                self.state = state
            self.eps = max(p["eps_min"], self.eps * p["eps_decay"])

        if not self.seen:
            raise RuntimeError("no gait finished without falling")
        self._say("checking the three best gaits it visited (2 more tries each)")
        for key in sorted(self.seen, key=mean, reverse=True)[:3]:
            for _ in range(2):
                attempt(dict(zip(st.FIELDS, key)), "final")
        best = dict(zip(st.FIELDS, best_key()))
        robot.set_gait(kind, best)
        with self.lock:
            self.best = {"params": best, "score": mean(best_key())}
        self._say("done")

    def _choose(self, state, cur, bounds):
        p = self.params
        valid = [i for i in range(len(st.ACTIONS)) if i == 0 or st.q_apply(cur, i, p["qstep"], bounds) != cur]
        if self.rng.random() < self.eps:
            return self.rng.choice(valid), True
        top = max(self.Q[state][i] for i in valid)
        return self.rng.choice([i for i in valid if self.Q[state][i] >= top - 1e-9]), False

    def _record(self, n, params, res, score, reward, state, action, explored, next_state, kind):
        steps = self.params["steps"]
        item = {"t": n, "params": dict(params), "outcome": res["outcome"], "yaw_step": round(res["yaw"] / steps, 2),
                "pitch": res["pitch"], "roll": res["roll"], "score": round(score, 2), "reward": round(reward, 2),
                "state": state, "next_state": next_state, "action": action, "explored": explored, "eps": round(self.eps, 3),
                "alpha": self.params["alpha"], "gamma": self.params["gamma"]}
        with self.lock:
            self.history.append(item)
            self.tries = max(self.tries, n)
            self.state = next_state
            self.last_action = action
            if self.seen:
                key = max(self.seen, key=lambda k: sum(self.seen[k]) / len(self.seen[k]))
                self.best = {"params": dict(zip(st.FIELDS, key)), "score": sum(self.seen[key]) / len(self.seen[key])}
        self.emit({"type": "try", "item": item, "Q": self.Q, "visits": self.visits, "state": self.state, "action": action,
                   "eps": self.eps, "best": self.best, "tries": self.tries})

    # ------------------------------------------------------------------ saving and loading the weights
    def save(self):
        with self.lock:
            data = {"version": VERSION, "saved": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": self.params["kind"], "params": self.params,
                    "states": self.names, "actions": [a[0] for a in st.ACTIONS], "Q": self.Q, "visits": self.visits,
                    "best": self.best, "tries": self.tries, "eps": self.eps, "history": self.history,
                    "visited": [{"params": dict(zip(st.FIELDS, k)), "scores": v} for k, v in self.seen.items()],
                    "rules": self._rules()}
        SAVE_DIR.mkdir(exist_ok=True)
        path = SAVE_DIR / f"qtable_{data['kind']}_{time.strftime('%Y%m%d-%H%M%S')}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path

    def _rules(self):
        rules = []
        for si, name in enumerate(self.names):
            tried = [i for i in range(len(st.ACTIONS)) if self.visits[si][i]]
            if tried:
                top = max(tried, key=lambda i: self.Q[si][i])
                rules.append({"when": name, "do": st.ACTIONS[top][0], "q": round(self.Q[si][top], 2), "tried": self.visits[si][top]})
        return rules

    def files(self):
        return sorted(f.name for f in SAVE_DIR.glob("qtable_*.json")) if SAVE_DIR.exists() else []

    def load(self, name):
        if self.running:
            raise ValueError("stop the learning first")
        path = SAVE_DIR / Path(name).name           # never a path outside the folder
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != VERSION or len(data["Q"]) != len(self.names) or len(data["Q"][0]) != len(st.ACTIONS):
            raise ValueError("that file does not match this version of the learner")
        with self.lock:
            self.params = check_params(data.get("params", {}))
            self.Q = [[float(x) for x in row] for row in data["Q"]]
            self.visits = [[int(x) for x in row] for row in data["visits"]]
            self.history = list(data.get("history", []))
            self.seen = {tuple(v["params"][f] for f in st.FIELDS): list(v["scores"]) for v in data.get("visited", [])}
            self.best = data.get("best")
            self.tries = int(data.get("tries", len(self.history)))
            self.eps = float(data.get("eps", self.params["eps_start"]))
            self.state = self.history[-1]["next_state"] if self.history else None
            self.last_action = None
        self._say(f"loaded {path.name}")

    def write_tuning(self):
        """Put the best gait into tuning.json (the file the robot reads at start-up)."""
        if not self.best:
            raise ValueError("nothing learned yet")
        st.save_tuning({self.params["kind"]: self.best["params"]})
