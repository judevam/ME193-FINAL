"""Whitelisted skills and the validator. The model never runs anything directly: its plan
is checked here, arguments are clamped, and only known skills are executed."""
import re
import time

from arduino.app_utils import Bridge

from imu import imu

MAX_STEPS = 5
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


def validate(result):
    """Turn the model's JSON into a safe list of (skill, args). Raises ValueError if bad.
    The code, not the model, makes sure a finished plan ends with say_done."""
    plan = result.get("plan")
    if not isinstance(plan, list) or not plan or len(plan) > MAX_STEPS:
        raise ValueError("bad plan")
    steps = []
    for step in plan:
        skill = step.get("skill")
        if skill == "led_text":
            text = TEXT_OK.sub("", str(step.get("text", ""))).strip()[:MAX_TEXT]
            if not text:
                raise ValueError("empty text")
            steps.append(("led_text", {"text": text}))
        elif skill in ("report_yaw", "report_tilt", "say_done"):
            steps.append((skill, {}))
        elif skill == "unsupported":
            reason = step.get("reason", "other")
            steps.append(("unsupported", {"reason": reason if reason in REFUSALS else "other"}))
        else:
            raise ValueError(f"unknown skill {skill!r}")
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


def report_yaw():
    if not imu.working():
        return NO_IMU
    return f"My yaw is {imu.yaw_degrees():.1f} degrees (turned since power-on, from the gyro, so it slowly drifts)."


def report_tilt():
    if not imu.working():
        return NO_IMU
    pitch, roll = imu.tilt_degrees()
    return f"My tilt is pitch {pitch:.1f} degrees, roll {roll:.1f} degrees."
