"""Whitelisted skills and the validator. The model never runs anything directly: its plan
is checked here, arguments are clamped, and only known skills are executed."""
import re
import time

from arduino.app_utils import Bridge

import brain
from imu import imu

MAX_STEPS = 5          # steps in one plan
MAX_GAIT_STEPS = 5     # walking steps per movement command
MAX_TOTAL_GAIT = 8     # walking steps in one whole plan
FALL_DEGREES = 45      # tilt beyond this while moving = fell over: servos off
GAIT_SPEED = 2         # 1 slow .. 3 fast (the caution dial will set this later)
GAIT_KIND = {"walk": "fwd", "back": "back", "left": "left", "right": "right"}
MAX_TEXT = 12
TEXT_OK = re.compile(r"[^a-zA-Z0-9 .,!?']")

# The robot's own words for each refusal category (the model only picks the category).
REFUSALS = {
    "question": "I can't answer questions, I only control the robot.",
    "math": "I can't do math, I only control the robot.",
    "code": "I can't write or run code.",
    "chat": "I can't chat or tell stories, I only control the robot.",
    "unsafe": "I won't do that, it isn't safe.",
    "physical": "My body can't do that.",
    "sensor": "I can't measure that. My only sensor is an IMU, so I can report yaw and tilt.",
    "other": "I can't do that. I can show text on my display and report yaw and tilt.",
}

NO_IMU = "I can't measure that right now, my IMU is not responding."


def validate(result, command):
    """Turn the model's plan into a safe list of (skill, args). Raises ValueError if bad.
    The code, not the model, makes sure a finished plan ends with say_done, and that any
    display text was really in the user's command."""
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
            steps.append(("led_text", {"text": text}))
        elif skill in ("report_yaw", "report_tilt", "say_done"):
            steps.append((skill, {}))
        elif skill in GAIT_KIND:
            asked = int(step.get("steps", 0))
            if asked < 1:
                raise ValueError("movement needs at least 1 step")
            steps.append((skill, {"steps": min(asked, MAX_GAIT_STEPS), "asked": asked}))
        elif skill == "unsupported":
            reason = step.get("reason", "other")
            steps.append(("unsupported", {"reason": reason if reason in REFUSALS else "other"}))
        else:
            raise ValueError(f"unknown skill {skill!r}")
    if sum(a["steps"] for s, a in steps if s in GAIT_KIND) > MAX_TOTAL_GAIT:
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


def run_gait(skill, steps, stop_event, timeout=45):
    """Walk or turn and wait for it to finish. Returns "ok", "stopped", "fell", "busy" or "timeout".
    While moving, a tilt beyond FALL_DEGREES (if the IMU works) turns the servos off."""
    if not Bridge.call("gait_start", GAIT_KIND[skill], steps, GAIT_SPEED):
        return "busy"
    deadline = time.time() + timeout
    last_log = 0.0
    while time.time() < deadline:
        if stop_event.is_set():
            Bridge.call("gait_stop")
            for _ in range(50):   # let the legs return to rest (up to 5 s)
                if not Bridge.call("gait_busy"):
                    break
                time.sleep(0.1)
            return "stopped"
        if imu.working():
            pitch, roll = imu.tilt_degrees()
            if abs(pitch) > FALL_DEGREES or abs(roll) > FALL_DEGREES:
                Bridge.call("servos_off")
                return "fell"
        if not Bridge.call("gait_busy"):
            return "ok"
        if time.time() - last_log > 0.5:   # visible in the app log; useful with no servos attached
            last_log = time.time()
            print("gait pose:", Bridge.call("gait_pose"), flush=True)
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
