"""Whitelisted skills and the validator. The model never runs anything directly: its plan
is checked here, arguments are clamped, and only known skills are executed."""
import json
import math
import re
import time
from pathlib import Path

from arduino.app_utils import Bridge

import brain
import display
from imu import imu
from pose import POSE
from memory import Memory

MEM = Memory()         # what the robot just did, remembered headings and counters (see memory.py)

MAX_STEPS = 10         # steps in one plan
MAX_GAIT_STEPS = 5     # walking steps per movement command
MAX_TOTAL_GAIT = 36    # walking steps in one whole plan (a turn counts as degrees / TURN_RATE_DEFAULT steps)
PLAN_TIMEOUT = 240     # seconds: a plan that runs longer than this is stopped
MAX_TURN_DEG = 360     # degrees in one turn command
TURN_RATE_DEFAULT = 15.0   # degrees per step to assume until the IMU has measured the real rate
FALL_DEGREES = 45      # tilt beyond this while moving = fell over: servos off
GAIT_SPEED = 1         # 1 slow .. 3 fast. Keep at 1 for the first tests on the real robot (the caution dial will set this later)
GAIT_KIND = {"walk": "fwd", "back": "back", "left": "left", "right": "right"}
MAX_TEXT = 12
TEXT_OK = re.compile(r"[^a-zA-Z0-9 .,!?']")

# Gait numbers and recorded moves, written by tools/calibrate_ui.py. Missing file = the sketch's built-in defaults.
TUNING_FILE = Path(__file__).parent / "tuning.json"
KINDS = ["fwd", "back", "left", "right"]


def load_tuning():
    try:
        return json.loads(TUNING_FILE.read_text())
    except Exception as exc:
        print("tuning.json not loaded:", exc, flush=True)
        return {}


TUNING = load_tuning()
ARMED = False          # True once the legs have moved under their own power since the servos were last turned off or the robot fell


def apply_tuning(tries=15):
    """Send the gait numbers in tuning.json to the sketch. Retries a few seconds while the sketch is still starting."""
    gait = TUNING.get("gait", {})
    settle = int(TUNING.get("settle_ms", 80))
    for _ in range(tries):
        try:
            for i, kind in enumerate(KINDS):
                g = gait.get(kind, {})
                Bridge.call("set_gait", i, int(g.get("reach", 30)), int(g.get("push", 8)),
                            int(g.get("trim_l", 0)), int(g.get("trim_r", 0)), settle if i == 0 else -1)
            print("gait tuning applied:", Bridge.call("get_gait"), flush=True)
            return True
        except Exception:
            time.sleep(1)
    print("could not apply gait tuning (sketch not answering)", flush=True)
    return False

# The robot's own words for each refusal category (the model only picks the category).
REFUSALS = {
    "question": "I can't answer questions, I only control the robot.",
    "math": "I can't do math, I only control the robot.",
    "code": "I can't write or run code.",
    "chat": "I can't chat or tell stories, I only control the robot.",
    "unsafe": "I won't do that, it isn't safe.",
    "physical": "My body can't do that.",
    "sensor": "I can't measure that. My only sensor is an IMU, so I can report yaw and tilt.",
    "feature": "I can only show plain text once. I can't set how long, blink, or change colors.",
    "other": "I can't do that. I can show text on my display and report yaw and tilt.",
}

NO_IMU = "I can't measure that right now, my IMU is not responding."


def _w(n):
    return ("walk", {"steps": n, "asked": n})


def _spin(kind, n):
    return (kind, {"steps": n, "asked": n})


def _turn(direction, deg):
    return ("turn", {"dir": direction, "deg": deg})


# Routines the model can ask for by name ("do square"). Written here, in code, out of the same checked pieces.
MACROS = {
    "square": [_w(2), _turn("left", 90)] * 4,
    "circle": [_w(1), _turn("left", 30)] * 12,
    "patrol": [_w(3), _turn("left", 180), _w(3), _turn("left", 180)],
    "dance": [_spin("left", 1), _spin("right", 2), _spin("left", 1), _w(1), ("back", {"steps": 1, "asked": 1})],
}
assert sorted(MACROS) == sorted(brain.MACRO_NAMES), "brain.MACRO_NAMES and skills.MACROS must list the same routines"


def gait_cost(skill, args):
    """Walking steps a validated step is expected to take (used to cap one plan)."""
    if skill in GAIT_KIND:
        return args["steps"]
    if skill == "turn":
        return math.ceil(args["deg"] / TURN_RATE_DEFAULT)
    if skill == "face":
        return 6
    return 0


def _name(step, command, notes):
    """A heading name must be one plain word, and the user must really have said it."""
    name = re.sub(r"[^a-z]", "", str(step.get("name", "")).lower())[:12]
    if not name:
        raise ValueError("empty name")
    if not brain.grounded(name, command):
        raise ValueError("name is not from the command")
    return name


def validate(result, command, notes=None):
    """Turn the model's plan into a safe list of (skill, args). Raises ValueError if bad.
    The code, not the model, makes sure a finished plan ends with say_done, and that any display text or heading
    name was really in the user's command. "again" and "undo" are expanded here from what the robot really did.
    `notes` (a list) collects what the checker changed, for the safety panel."""
    notes = notes if notes is not None else []
    plan = result.get("plan")
    if not isinstance(plan, list) or not plan or len(plan) > MAX_STEPS:
        raise ValueError("bad plan")
    steps = []
    for step in plan:
        skill = step.get("skill")
        if skill == "led_text":
            full = TEXT_OK.sub("", str(step.get("text", ""))).strip()
            if not full:
                raise ValueError("empty text")
            if not brain.grounded(full, command):
                raise ValueError("display text is not from the command")
            text = full[:MAX_TEXT]
            if text != full:
                notes.append(f"display text cut to {MAX_TEXT} characters")
            steps.append(("led_text", {"text": text}))
        elif skill in ("report_yaw", "report_tilt", "say_done", "status"):
            steps.append((skill, {}))
        elif skill in GAIT_KIND:
            asked = int(step.get("steps", 0))
            if asked < 1:
                raise ValueError("movement needs at least 1 step")
            if asked > MAX_GAIT_STEPS:
                notes.append(f"{skill} {asked} steps limited to {MAX_GAIT_STEPS}")
            steps.append((skill, {"steps": min(asked, MAX_GAIT_STEPS), "asked": asked}))
        elif skill == "turn":
            deg = int(step.get("deg", 0))
            direction = step.get("dir")
            if direction not in ("left", "right") or deg < 1:
                raise ValueError("bad turn")
            if deg > MAX_TURN_DEG:
                notes.append(f"turn {deg} degrees limited to {MAX_TURN_DEG}")
            steps.append(("turn", {"dir": direction, "deg": min(deg, MAX_TURN_DEG)}))
        elif skill in ("again", "undo"):
            seq = MEM.repeat_plan(int(step.get("times", 1))) if skill == "again" else MEM.undo_plan()
            if not seq:
                steps.append(("unsupported", {"reason": "other", "text": "There is nothing to " +
                                              ("repeat" if skill == "again" else "undo") + " yet."}))
            else:
                notes.append(f"{skill}: expanded from memory into {len(seq)} step(s)")
                steps.extend(seq)
        elif skill == "mark":
            steps.append(("mark", {"name": _name(step, command, notes)}))
        elif skill == "face":
            steps.append(("face", {"name": _name(step, command, notes)}))
        elif skill == "macro":
            name = str(step.get("name", ""))
            if name in MACROS:
                notes.append(f"routine '{name}' expanded into {len(MACROS[name])} step(s)")
                steps.extend((sk, dict(a)) for sk, a in MACROS[name])
            elif name in TUNING.get("moves", {}):
                steps.append(("move", {"name": name}))
            else:
                raise ValueError(f"unknown routine {name!r}")
        elif skill == "mood":
            name = str(step.get("name", ""))
            if name not in brain.MOOD_NAMES:
                raise ValueError(f"unknown mood {name!r}")
            steps.append(("mood", {"name": name}))
        elif skill == "scene":
            name = str(step.get("name", ""))
            if name not in brain.SCENE_NAMES:
                raise ValueError(f"unknown screen effect {name!r}")
            steps.append(("scene", {"name": name}))
        elif skill == "art":
            name = str(step.get("name", ""))
            if name not in display.art_names():
                raise ValueError(f"unknown picture {name!r}")
            steps.append(("art", {"name": name}))
        elif skill == "unsupported":
            reason = step.get("reason", "other")
            steps.append(("unsupported", {"reason": reason if reason in REFUSALS else "other"}))
        else:
            raise ValueError(f"unknown skill {skill!r}")
    if len(steps) > 60:
        raise ValueError("plan too long")
    if sum(gait_cost(s, a) for s, a in steps) > MAX_TOTAL_GAIT:
        raise ValueError("too much movement in one command")
    if steps[-1][0] not in ("say_done", "unsupported"):
        steps.append(("say_done", {}))
    return steps


def run_led_text(text, stop_event, timeout=30):
    Bridge.call("show_text", text)
    deadline = time.time() + timeout
    time.sleep(0.2)
    while time.time() < deadline and not stop_event.is_set():
        if not Bridge.call("text_busy"):
            return
        time.sleep(0.2)


def emergency_stop():
    """Called the moment 'stop' arrives: the legs go back to their raised rest pose."""
    try:
        Bridge.call("gait_stop")
    except Exception:
        pass


def face(mode, secs=None):
    """Set the face on the display (idle, think, walk, happy, refuse or any mood in display.ALL_FACES). secs: how long it stays
    (0 = until changed; None = the default). Never raises: the face is decoration, so a screen problem must not stop the robot."""
    try:
        if secs is None:
            Bridge.call("set_face", mode)
        else:
            Bridge.call("set_face_for", mode, int(secs))
    except Exception:
        pass


def servo_info():
    """'ok', or why the servos cannot move (e.g. the PCA9685 driver board is not answering)."""
    try:
        return str(Bridge.call("servo_info"))
    except Exception as exc:
        return f"no answer from the sketch: {exc}"


def servo_angles():
    """Current angle of each servo as a list of ints, or None where that servo is limp (off)."""
    parts = str(Bridge.call("gait_pose")).split()[0].split(",")
    return [None if p == "off" else int(p) for p in parts]


def servo_test(index, value, relative, stop_event, timeout=15):
    """Calibration helper (NOT reachable by the model). Moves ONE servo (0 swing L, 1 lift L, 2 lift R,
    3 swing R), never more than a few degrees per command, slowly. The other servos are not touched.
      * A servo that is limp has no known position: its first command (absolute angle) is where it starts,
        and it jumps there at once, so give the angle it is physically at.
      * After that, each command moves it slowly, at most 15 degrees from where it is.
    value is an angle, or a number of degrees to add when relative is True. Returns a message."""
    if not 0 <= index <= 3:
        return "servo number must be 0-3"
    info = servo_info()
    if info != "ok":
        return info
    before = servo_angles()[index]
    if relative:
        if before is None:
            return f"servo {index} is limp. Give it an absolute starting angle first, e.g. servo {index} 90 (where it is now)."
        angle = before + value
    else:
        angle = value
    if not Bridge.call("servo_test", index, angle):
        return "busy, try again in a moment"
    deadline = time.time() + timeout
    while time.time() < deadline and not stop_event.is_set():
        if not Bridge.call("gait_busy"):
            now = servo_angles()[index]
            if before is None:
                return f"servo {index} started holding at {now} degrees. Next commands move it slowly (max 15 degrees each)."
            note = "" if abs(angle - now) <= 1 else f" (limited: it moves at most 15 degrees per command, and only within its safe range)"
            return f"servo {index} is at {now} degrees{note}"
        time.sleep(0.1)
    Bridge.call("gait_stop")
    return "stopped"


def run_gait(skill, steps, stop_event, timeout=45, speed=None, stats=None):
    """Walk or turn and wait for it to finish. Returns "ok", "stopped", "fell", "busy" or "timeout".
    While moving, a tilt beyond FALL_DEGREES (if the IMU works) turns the servos off."""
    speed = speed or int(TUNING.get("speed", GAIT_SPEED))
    if not Bridge.call("gait_start", GAIT_KIND[skill], steps, max(1, min(3, speed))):
        return "busy" if servo_info() == "ok" else "nodriver"
    global ARMED
    ARMED = True
    POSE.start(skill, steps)
    outcome = wait_motion(stop_event, timeout, stats)
    POSE.finish(outcome)
    return outcome


def move_spec(move):
    """A move from tuning.json -> the text the sketch plays: '<repeat>|<rest>|<ms>:<a0>,<a1>,<a2>,<a3>;...'
    (an angle of None becomes '-', meaning leave that servo where it is)."""
    keys = ";".join("%d:%s" % (int(k["ms"]), ",".join("-" if a is None else str(int(a)) for a in k["a"]))
                    for k in move["keys"])
    return "%d|%d|%s" % (max(1, min(5, int(move.get("repeat", 1)))), 1 if move.get("rest", True) else 0, keys)


def _wrap(angle):
    return (angle + 180.0) % 360.0 - 180.0


YAW_LEFT = {"sign": None}                                   # which way the gyro yaw goes when turning left (measured once)
TURN_RATE = {"deg": float(TUNING.get("turn_rate", TURN_RATE_DEFAULT))}   # degrees per step, refined while turning


def turn_degrees(direction, deg, stop_event):
    """Turn on the spot by about `deg` degrees. With a working IMU this is closed-loop: turn a few steps, measure the
    real change with the gyro, and repeat until close (it also learns the degrees-per-step and which way is left).
    Without the IMU it falls back to counting steps at the assumed rate. Returns (outcome, degrees turned)."""
    deg = max(1, min(MAX_TURN_DEG, int(deg)))
    want_left = direction == "left"
    if not imu.working():
        remaining = max(1, round(deg / TURN_RATE["deg"]))
        while remaining > 0:
            n = min(remaining, MAX_GAIT_STEPS)
            outcome = run_gait("left" if want_left else "right", n, stop_event)
            if outcome != "ok":
                return outcome, 0
            remaining -= n
        return "ok", deg
    sign = YAW_LEFT["sign"] or 1
    target = deg if want_left else -deg          # in "left is positive" degrees
    progress, stalled = 0.0, 0
    for _ in range(12):
        rate = TURN_RATE["deg"]
        err = target - progress
        if abs(err) <= max(8.0, 0.6 * rate):
            return "ok", abs(progress)
        kind = "left" if err > 0 else "right"
        n = max(1, min(3, round(abs(err) / rate)))
        before = imu.yaw_degrees()
        outcome = run_gait(kind, n, stop_event)
        if outcome != "ok":
            return outcome, abs(progress)
        time.sleep(0.4)                           # let the last bit of motion settle before reading the gyro
        dy = _wrap(imu.yaw_degrees() - before)
        if abs(dy) < 3.0:
            stalled += 1
            if stalled >= 2:
                return "stalled", abs(progress)
            continue
        stalled = 0
        if YAW_LEFT["sign"] is None:
            YAW_LEFT["sign"] = sign = 1 if dy * (1 if kind == "left" else -1) > 0 else -1
        progress += sign * dy
        TURN_RATE["deg"] = max(4.0, min(30.0, 0.5 * rate + 0.5 * abs(dy) / n))
    return "ok", abs(progress)


def mark_heading(name):
    """Remember the current heading (gyro yaw) under `name`. False if there is no IMU."""
    if not imu.working():
        return False
    MEM.marks[name] = imu.yaw_degrees()
    return True


def face_heading(name, stop_event):
    """Turn back to a remembered heading. Returns (outcome, degrees turned); outcome 'unknown' / 'noimu' if it cannot."""
    if name not in MEM.marks:
        return "unknown", 0
    if not imu.working():
        return "noimu", 0
    delta = _wrap(MEM.marks[name] - imu.yaw_degrees())          # in gyro-yaw degrees
    if abs(delta) <= 8.0:
        return "ok", 0
    left = (delta > 0) == ((YAW_LEFT["sign"] or 1) > 0)
    return turn_degrees("left" if left else "right", abs(delta), stop_event)


def run_move(move, stop_event, timeout=60):
    """Play a keyframe move (a dict like the ones in tuning.json, or the name of one). Same outcomes and safety
    checks as walking: "ok", "stopped", "fell", "busy", "nodriver", "timeout" (or "unknown" for a missing name)."""
    if isinstance(move, str):
        move = TUNING.get("moves", {}).get(move)
        if not move:
            return "unknown"
    if not Bridge.call("play_keys", move_spec(move)):
        return "busy" if servo_info() == "ok" else "nodriver"
    global ARMED
    ARMED = True
    POSE.begin_other("gesture: " + (move if isinstance(move, str) else "move"))
    outcome = wait_motion(stop_event, timeout)
    POSE.finish(outcome)
    return outcome


def run_spec(spec, stop_event, timeout=30, guard=True):
    """Play a raw keyframe spec (see move_spec). guard=False switches the tilt guard off: only for the stand-up learner, where the
    robot is MEANT to be tilted; the spec is still limited by the sketch's per-servo limits, speed limit and watchdog."""
    if not Bridge.call("play_keys", spec):
        return "busy" if servo_info() == "ok" else "nodriver"
    global ARMED
    ARMED = True
    POSE.begin_other("getting up" if not guard else "move")
    outcome = wait_motion(stop_event, timeout, guard=guard)
    POSE.finish(outcome)
    return outcome


def run_trial(skill, steps, stop_event, speed=None):
    """One measured attempt, used by tools/self_tune.py: walk or turn `steps` steps and report what the IMU saw.
    Returns {"outcome", "yaw" (degrees turned, gyro), "pitch"/"roll" (biggest tilt away from the start), "secs"},
    or {"error": ...} if the IMU is not working (nothing is measured without it, so nothing moves)."""
    if not imu.working():
        return {"error": "no IMU"}
    pitch0, roll0 = imu.tilt_degrees()
    stats = {"base": (pitch0, roll0), "pitch": 0.0, "roll": 0.0}
    yaw0, start = imu.yaw_degrees(), time.time()
    outcome = run_gait(skill, steps, stop_event, speed=speed, stats=stats)
    time.sleep(0.4)                                   # let the last bit of motion settle before reading the gyro
    turned = (imu.yaw_degrees() - yaw0 + 180.0) % 360.0 - 180.0     # the gyro yaw wraps at +-180
    return {"outcome": outcome, "yaw": round(turned, 1), "pitch": round(stats["pitch"], 1),
            "roll": round(stats["roll"], 1), "secs": round(time.time() - start, 1)}


def wait_motion(stop_event, timeout, stats=None, guard=True):
    """Wait for the sketch to finish moving. Honours `stop`, and turns the servos off if the robot tips over.
    If `stats` is given (see run_trial) it records the biggest tilt seen, relative to where the robot started."""
    deadline = time.time() + timeout
    last_log = 0.0
    while time.time() < deadline:
        if stats is not None and imu.working():
            p, r = imu.tilt_degrees()
            stats["pitch"] = max(stats["pitch"], abs(p - stats["base"][0]))
            stats["roll"] = max(stats["roll"], abs(r - stats["base"][1]))
        if stop_event.is_set():
            Bridge.call("gait_stop")
            for _ in range(50):   # let the legs return to rest (up to 5 s)
                if not Bridge.call("gait_busy"):
                    break
                time.sleep(0.1)
            return "stopped"
        if POSE.moving and POSE.total:                  # keep the map's step count up to date
            try:
                m = re.search(r"left=(\d+)", str(Bridge.call("gait_pose")))
                if m:
                    POSE.update(int(m.group(1)))
            except Exception:
                pass
        if guard and imu.working():
            pitch, roll = imu.tilt_degrees()
            if abs(pitch) > FALL_DEGREES or abs(roll) > FALL_DEGREES:
                Bridge.call("servos_off")
                globals()["ARMED"] = False
                return "fell"
        if not Bridge.call("gait_busy"):
            return "ok"
        if time.time() - last_log > 0.5:   # visible in the app log; useful with no servos attached
            last_log = time.time()
            tilt = "  tilt pitch %.0f roll %.0f" % imu.tilt_degrees() if imu.working() else "  (no IMU)"
            print("gait pose:", Bridge.call("gait_pose"), tilt, flush=True)
        time.sleep(0.1)
    Bridge.call("gait_stop")
    return "timeout"


def report_yaw():
    if not imu.working():
        return NO_IMU
    return f"My yaw is {imu.yaw_degrees():.1f} degrees (turned since power-on, from the gyro, so it slowly drifts)."


def report_tilt():
    if not imu.working():
        return NO_IMU
    pitch, roll = imu.tilt_degrees()
    return f"My tilt is pitch {pitch:.1f} degrees, roll {roll:.1f} degrees."
