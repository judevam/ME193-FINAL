"""The walker teaches itself to walk straight and to turn, using its IMU as the judge.

    pip install paho-mqtt matplotlib
    python tools\\self_tune.py                     tune forward, back, left and right (needs the IMU wired)
    python tools\\self_tune.py --kinds fwd left    only some moves
    python tools\\self_tune.py --simulate          try the learning loop on a made-up robot (no hardware)
    python tools\\self_tune.py --method qtable     learn with a Q table instead (see below; about 40 tries per move)

Q-TABLE METHOD (--method qtable), the same idea as RL and Q-tables/walker_qlearn.py in the ME193 repo:
  state   what the last try looked like, from the IMU: yaw (veers one way / straight / veers the other way; for turns:
          too slow / on target / too fast) x tilt (calm / rocking). 6 states.
  action  one small change to the gait: reach +-2, push +-2, trim L +-2, trim R +-2, or hold. 9 actions.
          It never strays more than --radius (8) degrees from the numbers in tuning.json, so it cannot wander into a tip-over.
  reward  how much the score improved because of that change (a fall is -50).
  update  Q[state][action] += alpha * (reward + gamma * max Q[next state] - Q[state][action]), epsilon-greedy
          (explores a lot at first, less later). The finished table is printed, saved as JSON and drawn as a heat map:
          each row reads as a rule, e.g. "veering left and calm -> trim R +2".
  At the end the three best gaits it visited are re-measured twice and the best of those is kept.

HOW THE DEFAULT (evolution strategy) LEARNS (a simple "evolution strategy", not a neural network):
  1. It starts from the gait numbers in tuning.json (reach, push back, trim L, trim R).
  2. It makes a small random change to them, runs a few steps, and the IMU says what happened:
       - yaw     how far the robot turned (the gyro). Walking straight should give about 0.
       - tilt    how far it rocked (pitch / roll). Big rocking means it is about to tip over.
  3. Each try gets a score. If the new numbers score better than the best so far they become the new best,
     and the random changes get bigger; if not they get smaller (the "1/5 success rule").
  4. After each try it walks the opposite way (back for forward, right for left, ...) so it stays in the same spot.

WHAT IT SCORES:
  forward / back   the biggest stride (reach + push back) that stays straight (yaw near 0) and stable (little tilt).
                   NOTE: the IMU cannot measure distance walked, so "stride" is the size of the leg swing, not metres.
  left / right     the turning rate (degrees per step) up to --turn-target, while staying stable. Right must turn
                   the opposite way to left; the robot works out which way "left" is from its first try.
  A fall (or a tilt past the app's 45 degree guard) scores very badly and the robot stops and waits for you.

SAFETY: robot on the floor, clear space around it, your hand near the servo battery. Ctrl+C stops it and turns the
servos off. Every number is kept inside the same limits the sketch enforces. Nothing is saved to tuning.json
unless you pass --save.
"""
import argparse
import csv
import json
import math
import random
import re
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TUNING = HERE.parent / "app" / "me193-walker" / "python" / "tuning.json"
LOG = HERE / "self_tune_log.csv"
PLOT = HERE / "self_tune_plot.png"
HOST, BASE = "test.mosquitto.org", "ME193/q/jude"

KINDS = ["fwd", "back", "left", "right"]
OPPOSITE = {"fwd": "back", "back": "fwd", "left": "right", "right": "left"}
FIELDS = ["reach", "push", "trim_l", "trim_r"]
BOUNDS = {"reach": (5, 40), "push": (0, 20), "trim_l": (-15, 15), "trim_r": (-15, 15)}   # inside the sketch's limits
SIGMA0 = {"reach": 4.0, "push": 3.0, "trim_l": 3.0, "trim_r": 3.0}
TILT_SOFT = 10.0          # degrees of rocking that are fine; more is penalised
DEFAULTS = {"reach": 30, "push": 8, "trim_l": 0, "trim_r": 0}


# ------------------------------------------------------------------ the robot (real or simulated)
class Robot:
    """The real walker, over MQTT, using the app's direct `gait` commands."""
    def __init__(self):
        import paho.mqtt.client as mqtt
        self.replies, self.got, self.lock = [], threading.Event(), threading.Lock()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_message = lambda c, u, m: (self.replies.append(m.payload.decode(errors="replace")), self.got.set())
        self.client.connect(HOST, 1883, keepalive=30)
        self.client.subscribe(BASE)
        self.client.loop_start()

    def ask(self, command, wait=90.0):
        with self.lock:
            self.replies.clear()
            self.got.clear()
            self.client.publish(f"{BASE}/cmd", command)
            if not self.got.wait(wait):
                raise RuntimeError(f"no reply to '{command}': is the app running and the board online?")
            time.sleep(0.05)
            return self.replies[-1]

    def check(self):
        r = self.ask("gait imu", 15)
        if "not working" in r:
            sys.exit("The IMU is not working. Wire it (SDA, SCL, 3.3 V, GND), restart the app, and try again.")
        print("Robot says:", r)

    def set_gait(self, kind, p):
        self.ask("gait set %s %d %d %d %d" % (kind, p["reach"], p["push"], p["trim_l"], p["trim_r"]), 15)

    def trial(self, kind, steps):
        r = self.ask(f"gait trial {kind} {steps}")
        m = re.match(r"TRIAL (\{.*\})", r)
        if not m:
            raise RuntimeError(r)
        res = json.loads(m.group(1))
        if "error" in res:
            raise RuntimeError(res["error"])
        return res

    def move(self, kind, steps):                     # unscored, to get back to where it started
        self.ask(f"gait run {kind} {steps}")

    def stop(self):
        self.client.publish(f"{BASE}/cmd", "stop")

    def off(self):
        try:
            self.ask("servo off", 5)
        except Exception:
            pass


class Sim:
    """A made-up robot to test the learning loop. It veers left unless trim R is lower than trim L, rocks more with a
    bigger stride, and turns faster with more reach. Its 'true' answers are hidden from the optimiser."""
    def __init__(self, seed=1):
        self.rng = random.Random(seed)
        self.p = {k: dict(DEFAULTS) for k in KINDS}
        self.bias = {"fwd": 2.5, "back": -1.8, "left": 0.0, "right": 0.0}

    def check(self):
        print("Simulated robot (no hardware).")

    def set_gait(self, kind, p):
        self.p[kind] = dict(p)

    def trial(self, kind, steps):
        p = self.p[kind]
        noise = lambda s: self.rng.gauss(0, s)
        tilt = max(0.0, 0.30 * (p["reach"] + p["push"]) - 3.0 + noise(0.7))
        if kind in ("fwd", "back"):
            sign = 1 if kind == "fwd" else -1
            yaw_step = self.bias[kind] + 0.7 * sign * (p["trim_r"] - p["trim_l"]) + noise(0.5)
        else:
            sign = 1 if kind == "left" else -1
            yaw_step = sign * (0.55 * p["reach"] + 0.3 * abs(p["trim_r"] - p["trim_l"]) - 0.1 * p["push"]) + noise(0.8)
        if tilt > 24:
            return {"outcome": "fell", "yaw": 0.0, "pitch": round(tilt, 1), "roll": round(tilt / 2, 1), "secs": 5.0}
        return {"outcome": "ok", "yaw": round(yaw_step * steps, 1), "pitch": round(tilt, 1),
                "roll": round(tilt / 2, 1), "secs": 6.0}

    def move(self, kind, steps):
        pass

    def stop(self):
        pass

    def off(self):
        pass


# ------------------------------------------------------------------ scoring and search
def score(kind, p, res, steps, turn_dir, turn_target):
    """Higher is better. See the module docstring."""
    if res["outcome"] != "ok":
        return -100.0
    tilt = max(res["pitch"], res["roll"])
    penalty = 3.0 * max(0.0, tilt - TILT_SOFT)
    if kind in ("fwd", "back"):
        return (p["reach"] + p["push"]) - 3.0 * abs(res["yaw"]) / steps - penalty
    rate = res["yaw"] / steps * turn_dir                 # positive = turning the way this move is meant to
    return min(rate, turn_target) - penalty


def clamp(p, bounds=BOUNDS):
    return {f: int(max(bounds[f][0], min(bounds[f][1], round(p[f])))) for f in FIELDS}


def mutate(p, sigma, rng):
    for _ in range(20):
        q = clamp({f: p[f] + rng.gauss(0, sigma[f]) if rng.random() < 0.6 else p[f] for f in FIELDS})
        if q != p:
            return q
    f = rng.choice(FIELDS)                               # force at least one change
    q = dict(p); q[f] += rng.choice([-1, 1])
    return clamp(q)


def fmt(p):
    return "reach %2d push %2d trimL %3d trimR %3d" % (p["reach"], p["push"], p["trim_l"], p["trim_r"])


def tune(robot, kind, start, trials, steps, turn_ref, turn_target, rng, writer, run_id, wait_after_fall):
    """(1+1) evolution strategy on one kind of move. Returns (best params, score history)."""
    turn_dir = {"left": turn_ref, "right": -turn_ref}.get(kind, 1)
    sigma = dict(SIGMA0)
    best, best_scores, falls, history = clamp(start), [], 0, []

    def attempt(p, label):
        nonlocal falls
        robot.set_gait(kind, p)
        res = robot.trial(kind, steps)
        s = score(kind, p, res, steps, turn_dir, turn_target)
        robot.move(OPPOSITE[kind], steps)                # walk back so it stays near the same spot
        writer.writerow([run_id, kind, label, p["reach"], p["push"], p["trim_l"], p["trim_r"], res["outcome"],
                         res["yaw"], res["pitch"], res["roll"], round(s, 2)])
        if res["outcome"] != "ok":
            falls += 1
            print(f"   !! {res['outcome']}: stopped. Stand the robot up in a clear spot.")
            wait_after_fall()
        return s, res

    s, res = attempt(best, "start")
    best_scores.append(s)
    history.append((0, s, s))
    print(f"[{kind}] start   {fmt(best)}  yaw {res['yaw']:6.1f}  tilt {max(res['pitch'], res['roll']):4.1f}  score {s:6.1f}")
    for t in range(1, trials + 1):
        if falls >= 3:
            print(f"[{kind}] three falls: stopping this move here.")
            break
        if t % 4 == 0:                                   # measure the best again: one lucky try must not win for good
            s2, _ = attempt(best, "recheck")
            best_scores.append(s2)
        cand = mutate(best, sigma, rng)
        s, res = attempt(cand, "try")
        mean_best = sum(best_scores) / len(best_scores)
        better = s > mean_best
        print(f"[{kind}] try {t:2d}  {fmt(cand)}  yaw {res['yaw']:6.1f}  tilt {max(res['pitch'], res['roll']):4.1f}  "
              f"score {s:6.1f}  {'BETTER' if better else ''}")
        if better:
            best, best_scores = cand, [s]
            sigma = {f: min(v * 1.2, 2 * SIGMA0[f]) for f, v in sigma.items()}
        else:
            sigma = {f: max(v * 0.9, 0.7) for f, v in sigma.items()}
        history.append((t, s, sum(best_scores) / len(best_scores)))
    robot.set_gait(kind, best)
    return best, history


# ------------------------------------------------------------------ Q-table learning
ACTIONS = [("hold", None, 0), ("reach +", "reach", 1), ("reach -", "reach", -1), ("push +", "push", 1), ("push -", "push", -1),
           ("trimL +", "trim_l", 1), ("trimL -", "trim_l", -1), ("trimR +", "trim_r", 1), ("trimR -", "trim_r", -1)]
STRAIGHT_STATES = ["veers - calm", "veers - rocking", "straight calm", "straight rocking", "veers + calm", "veers + rocking"]
TURN_STATES = ["too slow calm", "too slow rocking", "on target calm", "on target rocking", "too fast calm", "too fast rocking"]
OUT_QTABLE = HERE / "self_tune_qtable.json"
OUT_QPLOT = HERE / "self_tune_qtable.png"


def q_state(kind, res, steps, turn_dir, turn_target):
    """0..5 = (yaw error bin: low / ok / high) x (tilt: calm / rocking). A fall counts as 'ok yaw, rocking'."""
    if res["outcome"] != "ok":
        return 3
    rocking = 1 if max(res["pitch"], res["roll"]) > TILT_SOFT else 0
    if kind in ("fwd", "back"):
        err, tol = res["yaw"] / steps, 1.5                 # degrees of yaw per step; straight walking gives ~0
    else:
        err, tol = res["yaw"] / steps * turn_dir - turn_target, max(1.5, 0.15 * turn_target)
    return (0 if err < -tol else 2 if err > tol else 1) * 2 + rocking


def q_apply(p, action, qstep, bounds=BOUNDS):
    _, field, sign = ACTIONS[action]
    q = dict(p)
    if field:
        q[field] += sign * qstep
    return clamp(q, bounds)


def q_choose(Q, state, p, eps, rng, qstep, bounds=BOUNDS):
    valid = [i for i in range(len(ACTIONS)) if i == 0 or q_apply(p, i, qstep, bounds) != p]   # skip moves blocked by the limits
    if rng.random() < eps:
        return rng.choice(valid)
    best = max(Q[state][i] for i in valid)
    return rng.choice([i for i in valid if Q[state][i] >= best - 1e-9])


def tune_q(robot, kind, start, trials, steps, turn_ref, turn_target, rng, writer, run_id, wait_after_fall,
           alpha=0.3, gamma=0.5, eps0=0.6, eps_decay=0.95, qstep=2, radius=8):
    """Tabular Q-learning on one kind of move. Returns (best params, history, Q, visits, state names)."""
    turn_dir = {"left": turn_ref, "right": -turn_ref}.get(kind, 1)
    names = STRAIGHT_STATES if kind in ("fwd", "back") else TURN_STATES
    Q = [[0.0] * len(ACTIONS) for _ in names]
    visits = [[0] * len(ACTIONS) for _ in names]
    # trust region: never wander more than `radius` degrees from the numbers it started with (a real robot can tip)
    bounds = {f: (max(BOUNDS[f][0], start[f] - radius), min(BOUNDS[f][1], start[f] + radius)) for f in FIELDS}
    seen = {}                                            # params -> [scores, state] for gaits that did not fall
    falls = 0

    def attempt(p, label):
        nonlocal falls
        robot.set_gait(kind, p)
        res = robot.trial(kind, steps)
        s = score(kind, p, res, steps, turn_dir, turn_target)
        robot.move(OPPOSITE[kind], steps)
        writer.writerow([run_id, kind, label, p["reach"], p["push"], p["trim_l"], p["trim_r"], res["outcome"],
                         res["yaw"], res["pitch"], res["roll"], round(s, 2)])
        state = q_state(kind, res, steps, turn_dir, turn_target)
        if res["outcome"] == "ok":
            seen.setdefault(tuple(p[f] for f in FIELDS), [[], state])[0].append(s)
        else:
            falls += 1
            print(f"   !! {res['outcome']}: stopped. Stand the robot up in a clear spot.")
            wait_after_fall()
        return s, res, state

    def mean(key):
        return sum(seen[key][0]) / len(seen[key][0])

    def as_params(key):
        return dict(zip(FIELDS, key))

    p = clamp(start)
    s, res, st = attempt(p, "start")
    print(f"[{kind}] start   {fmt(p)}  yaw {res['yaw']:6.1f}  tilt {max(res['pitch'], res['roll']):4.1f}  score {s:6.1f}  state '{names[st]}'")
    history, eps = [(0, s, s)], eps0
    for t in range(1, trials + 1):
        if falls >= 4:
            print(f"[{kind}] four falls: stopping this move here.")
            break
        a = q_choose(Q, st, p, eps, rng, qstep, bounds)
        cand = q_apply(p, a, qstep, bounds)
        s2, res2, st2 = attempt(cand, "try")
        r = max(-50.0, min(50.0, s2 - s))                # reward: how much better (or worse) the change made it
        Q[st][a] += alpha * (r + gamma * max(Q[st2]) - Q[st][a])
        visits[st][a] += 1
        print(f"[{kind}] try {t:2d}  {fmt(cand)}  yaw {res2['yaw']:6.1f}  tilt {max(res2['pitch'], res2['roll']):4.1f}  "
              f"state '{names[st]}' + {ACTIONS[a][0]:8s} -> '{names[st2]}'  reward {r:6.1f}  eps {eps:.2f}")
        if res2["outcome"] == "ok":
            p, s, st = cand, s2, st2
        elif seen:                                       # fell: go back to the best gait known so far
            key = max(seen, key=mean)
            p, s, st = as_params(key), mean(key), seen[key][1]
        eps = max(0.1, eps * eps_decay)
        history.append((t, s2, max(mean(k) for k in seen) if seen else s2))
    if not seen:
        return clamp(start), history, Q, visits, names
    print(f"[{kind}] checking the three best gaits it visited (2 more tries each)...")
    for key in sorted(seen, key=mean, reverse=True)[:3]:
        for _ in range(2):
            attempt(as_params(key), "final")
    best = as_params(max(seen, key=mean))
    robot.set_gait(kind, best)
    return best, history, Q, visits, names


def print_q(kind, Q, visits, names):
    labels = [a[0] for a in ACTIONS]
    print(f"\nQ table for '{kind}'  (rows = state, columns = action, * = best learned action, . = never tried)")
    print("  " + " " * 18 + "".join(f"{l:>9s}" for l in labels))
    for si, name in enumerate(names):
        tried = [i for i in range(len(ACTIONS)) if visits[si][i]]
        top = max(tried, key=lambda i: Q[si][i]) if tried else None
        cells = ["      .  " if not visits[si][i] else f"{Q[si][i]:8.1f}" + ("*" if i == top else " ") for i in range(len(ACTIONS))]
        print(f"  {name:18s}" + "".join(cells))
    print("  Rules it learned:")
    for si, name in enumerate(names):
        tried = [i for i in range(len(ACTIONS)) if visits[si][i]]
        if tried:
            top = max(tried, key=lambda i: Q[si][i])
            print(f"    when '{name}':  {ACTIONS[top][0]}   (Q {Q[si][top]:.1f}, tried {visits[si][top]}x)")
        else:
            print(f"    when '{name}':  never seen")


def save_q(qdata):
    OUT_QTABLE.write_text(json.dumps(qdata, indent=2) + "\n", encoding="utf-8")
    print(f"Q tables saved to {OUT_QTABLE}")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    n = len(qdata)
    fig, axes = plt.subplots(1, n, figsize=(6.2 * n, 3.8), squeeze=False)
    for ax, (kind, d) in zip(axes[0], qdata.items()):
        im = ax.imshow(d["Q"], cmap="RdYlGn", aspect="auto", vmin=-max(5, abs(min(map(min, d["Q"])))), vmax=max(5, max(map(max, d["Q"]))))
        ax.set_xticks(range(len(d["actions"])), d["actions"], rotation=45, ha="right", fontsize=8)
        ax.set_yticks(range(len(d["states"])), d["states"], fontsize=8)
        for si, row in enumerate(d["Q"]):
            for ai, v in enumerate(row):
                if d["visits"][si][ai]:
                    ax.text(ai, si, f"{v:.0f}", ha="center", va="center", fontsize=7)
        ax.set_title(f"Q table: {kind}")
    fig.tight_layout(); fig.savefig(OUT_QPLOT, dpi=130)
    print(f"Q-table heat map saved to {OUT_QPLOT}")


def load_start():
    try:
        g = json.loads(TUNING.read_text()).get("gait", {})
    except Exception:
        g = {}
    return {k: {f: int(g.get(k, {}).get(f, DEFAULTS[f])) for f in FIELDS} for k in KINDS}


def save_tuning(best):
    data = json.loads(TUNING.read_text())
    for k, p in best.items():
        data.setdefault("gait", {})[k] = p
    TUNING.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Saved the learned numbers into {TUNING}. Push the app and restart it to use them.")


def plot(histories):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    fig, axes = plt.subplots(1, len(histories), figsize=(4.2 * len(histories), 3.4), squeeze=False)
    for ax, (kind, h) in zip(axes[0], histories.items()):
        ax.plot([x[0] for x in h], [x[1] for x in h], "o", color="#999", label="each try")
        ax.plot([x[0] for x in h], [x[2] for x in h], "-", color="#2563eb", lw=2, label="best so far")
        ax.set_title(kind); ax.set_xlabel("try"); ax.set_ylabel("score"); ax.grid(alpha=0.3)
    axes[0][0].legend()
    fig.tight_layout(); fig.savefig(PLOT, dpi=130)
    print(f"Learning curves saved to {PLOT}")


def main():
    ap = argparse.ArgumentParser(description="The walker tunes its own gait with its IMU.")
    ap.add_argument("--kinds", nargs="+", choices=KINDS, default=KINDS)
    ap.add_argument("--method", choices=["es", "qtable"], default="es", help="es = evolution strategy (default), qtable = Q-learning")
    ap.add_argument("--trials", type=int, default=None, help="tries per move (default 12 for es, 40 for qtable)")
    ap.add_argument("--qstep", type=int, default=2, help="qtable: how many degrees one action changes a number (default 2)")
    ap.add_argument("--radius", type=int, default=8, help="qtable: stay within this many degrees of the starting numbers (default 8)")
    ap.add_argument("--out", default=None, help="folder for the log, plots and Q tables (default: next to this script)")
    ap.add_argument("--steps", type=int, default=3, help="steps per try, 1-5 (default 3)")
    ap.add_argument("--turn-target", type=float, default=15.0, help="degrees per step to aim for when turning")
    ap.add_argument("--save", action="store_true", help="write the best numbers into tuning.json when done")
    ap.add_argument("--simulate", action="store_true", help="use a made-up robot (no hardware)")
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args()
    a.steps = max(1, min(5, a.steps))
    a.trials = a.trials or (40 if a.method == "qtable" else 12)
    if a.out:
        global LOG, PLOT, OUT_QTABLE, OUT_QPLOT
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        LOG, PLOT, OUT_QTABLE, OUT_QPLOT = out / LOG.name, out / PLOT.name, out / OUT_QTABLE.name, out / OUT_QPLOT.name
    rng = random.Random(a.seed)

    robot = Sim(a.seed or 1) if a.simulate else Robot()
    robot.check()
    if not a.simulate:
        print("\nPut the robot on the floor with clear space around it and your hand near the servo battery.")
        if input("Type go to start (anything else quits): ").strip().lower() != "go":
            return

    def wait_after_fall():
        if not a.simulate and input("   Press Enter when it is upright and clear (q quits): ").strip().lower() == "q":
            raise KeyboardInterrupt

    start = load_start()
    best, histories, turn_ref, qdata = {}, {}, 1, {}
    run_id = time.strftime("%Y%m%d-%H%M%S")
    new_file = not LOG.exists()
    try:
        with open(LOG, "a", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(["run", "kind", "label", "reach", "push", "trim_l", "trim_r", "outcome", "yaw", "pitch", "roll", "score"])
            if any(k in ("left", "right") for k in a.kinds):   # which way is "left"? the gyro tells us once
                robot.set_gait("left", start["left"])
                r = robot.trial("left", a.steps)
                robot.move("right", a.steps)
                turn_ref = 1 if r["yaw"] >= 0 else -1
                print(f"Turning left gave {r['yaw']} degrees, so turning right should give the opposite sign.\n")
            for kind in a.kinds:
                print(f"=== {kind} " + "=" * 50)
                if a.method == "qtable":
                    best[kind], histories[kind], Q, visits, names = tune_q(
                        robot, kind, start[kind], a.trials, a.steps, turn_ref, a.turn_target, rng, w, run_id,
                        wait_after_fall, qstep=a.qstep, radius=a.radius)
                    qdata[kind] = {"states": names, "actions": [x[0] for x in ACTIONS], "Q": Q, "visits": visits,
                                   "best": best[kind], "start": start[kind], "step_degrees": a.qstep, "radius": a.radius}
                    print_q(kind, Q, visits, names)
                else:
                    best[kind], histories[kind] = tune(robot, kind, start[kind], a.trials, a.steps, turn_ref,
                                                       a.turn_target, rng, w, run_id, wait_after_fall)
                f.flush()
    except KeyboardInterrupt:
        print("\nStopped by you.")
    finally:
        robot.stop()
        robot.off()

    print("\n=== What it learned ===")
    for k, p in best.items():
        print(f"  {k:5s} {fmt(p)}    (was {fmt(start[k])})")
    if histories:
        plot(histories)
    if qdata:
        save_q(qdata)
    if best and a.save and not a.simulate:
        save_tuning(best)
    elif best and not a.simulate:
        print("Not saved. Run again with --save, or copy these numbers into the calibration page.")


if __name__ == "__main__":
    main()
