"""ME193 walker: MQTT command -> LLM -> validator -> skills -> MQTT reply.

Topics:  ME193/q/jude/cmd (in)   ME193/q/jude (replies)   ME193/q/jude/status (what I'm doing)
Set USE_LLM = False to test the plumbing without the model.
"""
import json
import math
import os
import queue
import re
import threading
import time

import paho.mqtt.client as mqtt
from arduino.app_utils import *

import brain
import display
import personality
import skills
from imu import imu

MQTT_HOST = os.environ.get("MQTT_HOST", "test.mosquitto.org")
MQTT_PORT = 1883
BASE = "ME193/q/jude"
TOPIC_CMD = f"{BASE}/cmd"
TOPIC_REPLY = BASE
TOPIC_STATUS = f"{BASE}/status"
TOPIC_TOKENS = f"{BASE}/tokens"        # live token-by-token view of the model (mission control's neural view)
USE_LLM = os.environ.get("USE_LLM", "1") == "1"
# Calibration commands ("servo 0 100") that skip the model. Turn OFF before the demo: the topic is public.
SERVO_TEST = os.environ.get("SERVO_TEST", "1") == "1"

commands = queue.Queue()
stop_event = threading.Event()
busy = threading.Event()           # set while a command is being handled (the IMU reactions stay quiet then)
MEM = skills.MEM
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)


def status(text):
    print("status:", text, flush=True)
    client.publish(TOPIC_STATUS, text)


def reply(text):
    print("reply:", text, flush=True)
    client.publish(TOPIC_REPLY, text)


OUTCOMES = {
    "ok": "done", "stopped": "stopped", "fell": "FELL OVER, servos turned off", "busy": "busy, try again in a moment",
    "nodriver": "servo driver not responding", "timeout": "took too long, stopped", "unknown": "no move with that name",
}


def tuning_command(parts, command):
    """Calibration commands (not reachable by the model; only while SERVO_TEST is on):
         gait get                              the gait numbers now in the sketch
         gait set <kind> <reach> <push> <trimL> <trimR>   kind = fwd|back|left|right (degrees)
         gait settle <ms>                      pause after planting
         gait run <kind> <steps 1-5> [speed 1-3]          walk or turn, then report how it went
         move preview <repeat>|<rest 0/1>|<ms>:<a0>,<a1>,<a2>,<a3>;...   play keyframes ('-' = leave that servo)
         move play <name>                      play a move saved in tuning.json
         move list                             the saved move names"""
    sub = parts[1] if len(parts) > 1 else ""
    if parts[0] == "gait":
        if sub == "get":
            return "Gait (reach,push,trimL,trimR for fwd;back;left;right | settle ms): " + str(Bridge.call("get_gait"))
        if sub == "settle" and len(parts) == 3 and parts[2].isdigit():
            return "Gait " + str(Bridge.call("set_gait", -1, 0, 0, 0, 0, int(parts[2])))
        if sub == "set" and len(parts) == 7 and parts[2] in skills.KINDS and all(
                re.fullmatch(r"-?\d{1,2}", p) for p in parts[3:]):
            n = [int(p) for p in parts[3:]]
            return "Gait " + str(Bridge.call("set_gait", skills.KINDS.index(parts[2]), n[0], n[1], n[2], n[3], -1))
        if sub == "imu":
            return (("IMU working: yaw %.1f, pitch %.1f, roll %.1f" % ((imu.yaw_degrees(),) + imu.tilt_degrees())
                     + ("" if getattr(imu, "level_is_set", True) else " (level not set: stand the robot up and send 'imu level')"))
                    if imu.working() else "IMU not working")
        if sub == "trial" and len(parts) in (4, 5) and parts[2] in skills.KINDS and parts[3] in "12345" and len(parts[3]) == 1:
            skill = {"fwd": "walk", "back": "back", "left": "left", "right": "right"}[parts[2]]
            speed = int(parts[4]) if len(parts) == 5 and parts[4] in "123" else None
            skills.face("walk")
            result = skills.run_trial(skill, int(parts[3]), stop_event, speed=speed)
            skills.face("idle" if result.get("outcome") in ("ok", "stopped") else "refuse")
            return "TRIAL " + json.dumps(result)
        if sub == "run" and len(parts) in (4, 5) and parts[2] in skills.KINDS and parts[3] in "12345" and len(parts[3]) == 1:
            skill = {"fwd": "walk", "back": "back", "left": "left", "right": "right"}[parts[2]]
            speed = int(parts[4]) if len(parts) == 5 and parts[4] in "123" else None
            skills.face("walk")
            outcome = skills.run_gait(skill, int(parts[3]), stop_event, speed=speed)
            skills.face("idle")
            return f"{parts[2]} x{parts[3]}: {OUTCOMES.get(outcome, outcome)}"
        return "Usage: gait get | gait set <fwd|back|left|right> <reach> <push> <trimL> <trimR> | gait settle <ms> | gait run <kind> <1-5> [1-3]"
    if sub == "list":
        return "Saved moves: " + (", ".join(skills.TUNING.get("moves", {})) or "none")
    if sub == "play" and len(parts) == 3:
        outcome = skills.run_move(parts[2], stop_event)
        return f"move {parts[2]}: {OUTCOMES.get(outcome, outcome)}"
    if sub == "preview" and len(parts) >= 3:
        spec = command.strip().split(None, 2)[2]
        if not re.fullmatch(r"\d\|[01]\|[0-9:;,\- ]+", spec):
            return "That is not a valid move."
        if not Bridge.call("play_keys", spec):
            return OUTCOMES["busy"] if skills.servo_info() == "ok" else OUTCOMES["nodriver"]
        outcome = skills.wait_motion(stop_event, 60)
        return f"preview: {OUTCOMES.get(outcome, outcome)}"
    return "Usage: move preview <spec> | move play <name> | move list"


def imu_command(parts):
    """imu level (robot standing upright and still) | imu reset. Teaches the robot which way is up for the IMU, so it
    can be mounted in any orientation."""
    sub = parts[1] if len(parts) > 1 else ""
    if sub == "level":
        try:
            (pitch, roll), saved = imu.set_level()
        except ValueError as exc:
            return f"Level not set: {exc}."
        now_pitch, now_roll = imu.tilt_degrees()
        return (f"Level set. In this pose the IMU read pitch {pitch:.0f}, roll {roll:.0f}; now pitch {now_pitch:.1f}, roll {now_roll:.1f}."
                + ("" if saved else " (could not save the file, so this is lost when the app restarts)"))
    if sub == "reset":
        imu.reset_level()
        return "Level calibration cleared."
    return "Usage: imu level (robot standing upright and still) | imu reset"


def oled_command(parts):
    """Direct screen commands (they only draw, they never move a servo), used by mission control's OLED studio:
         oled mood <name> [secs]      a face (secs 0 = stay)        oled scene <name> [secs]     matrix | stars | radar | pulse | off
         oled draw <name> [secs]      a built-in or saved picture   oled prog <secs> <program>   a small drawing program
         oled bitmap <secs> <2048 hex digits>   a 128x64 picture   oled list                    what there is   oled off   back to the face"""
    sub = parts[1].lower() if len(parts) > 1 else ""
    secs = lambda i, default: int(parts[i]) if len(parts) > i and parts[i].lstrip("-").isdigit() else default
    if sub == "mood" and len(parts) >= 3:
        return f"Face: {parts[2]}." if display.mood(parts[2].lower(), secs(3, -1)) else f"I don't have a face called {parts[2]}. Faces: {', '.join(display.ALL_FACES)}."
    if sub == "scene" and len(parts) >= 3:
        return f"Scene: {parts[2]}." if display.scene(parts[2].lower(), secs(3, 10)) else f"I don't have a scene called {parts[2]}. Scenes: {', '.join(display.SCENES)}, off."
    if sub == "draw" and len(parts) >= 3:
        return f"Drawing: {parts[2]}." if display.draw(parts[2].lower(), secs(3, 8)) else f"I don't have a picture called {parts[2]}. Pictures: {', '.join(display.art_names())}."
    if sub == "prog" and len(parts) >= 4 and parts[2].isdigit():
        return "Drawing shown." if display.program(" ".join(parts[3:]), int(parts[2])) else "That drawing program is not valid."
    if sub == "bitmap" and len(parts) == 4 and parts[2].isdigit():
        return "Picture shown." if display.bitmap(parts[3], int(parts[2])) else "That is not a valid 128x64 picture."
    if sub == "off":
        display.scene("off")
        display.mood("idle", 0)
        return "Back to the face."
    if sub == "list":
        return (f"Faces: {', '.join(display.ALL_FACES)}. Scenes: {', '.join(display.SCENES)}. Pictures: {', '.join(display.art_names())}.")
    return "Usage: oled mood <name> | scene <name> | draw <name> | prog <secs> <program> | bitmap <secs> <hex> | list | off"


def servo_command(command):
    """Calibration commands that skip the model: 'servo <0-3> <angle>' (one servo, slowly, angle 30-150),
    'servo off' (all limp). Only while SERVO_TEST is on. Returns True if the command was one of these."""
    parts = command.lower().split()
    if parts == ["i2c", "scan"] and SERVO_TEST:       # which devices answer on the I2C bus?
        reply("I2C devices found: " + str(Bridge.call("i2c_scan")))
        status("idle")
        return True
    if parts and parts[0] == "oled":                   # screen only: faces, scenes, drawings
        reply(oled_command(command.split()))
        status("idle")
        return True
    if parts and parts[0] == "imu":                    # which way is up for the IMU (calibration)
        reply("Calibration commands are turned off." if not SERVO_TEST else imu_command(parts))
        status("idle")
        return True
    if parts and parts[0] in ("gait", "move"):         # gait tuning and keyframe moves, from tools/calibrate_ui.py
        if not SERVO_TEST:
            reply("Calibration commands are turned off.")
        else:
            reply(tuning_command(parts, command))
        status("idle")
        return True
    if not parts or parts[0] != "servo":
        return False
    if not SERVO_TEST:
        reply("Servo test commands are turned off.")
        return True
    if parts[1:] == ["off"]:
        Bridge.call("servos_off")
        reply("Servos off (limp).")
    elif parts[1:] == ["where"]:
        reply("Servo angles (0 swing L, 1 lift L, 2 lift R, 3 swing R): " +
              ", ".join("off" if a is None else str(a) for a in skills.servo_angles()))
    elif len(parts) == 3 and parts[1].isdigit() and re.fullmatch(r"[+-]?\d+", parts[2]):
        relative = parts[2][0] in "+-"
        status(f"servo test: servo {parts[1]} {parts[2]}")
        reply(skills.servo_test(int(parts[1]), int(parts[2]), relative, stop_event))
    else:
        reply("Usage: servo <0-3> <angle>  |  servo <0-3> +5 or -5  |  servo where  |  servo off")
    status("idle")
    return True


FAIL_MESSAGES = {
    "stopped": "Stopped.",
    "fell": "I think I fell over, so I turned my servos off.",
    "busy": "I am still moving, so I could not start that.",
    "nodriver": "My servo driver is not responding, so I cannot move.",
    "timeout": "That took too long, so I stopped.",
    "stalled": "I tried to turn, but my IMU says I am not rotating, so I stopped.",
    "unknown": "I don't have a move with that name.",
}


class TokenFeed:
    """Publishes each token the model writes, with its probability and the model's own top choices (before the
    grammar), so the neural view can show what the model wanted next to what the grammar allowed."""
    def __init__(self, command):
        self.n = 0
        client.publish(TOPIC_TOKENS, json.dumps({"start": True, "cmd": command}))

    def add(self, piece, info):
        self.n += 1
        lp = info.get("logprob")
        top = [[t.get("token", ""), round(math.exp(t["logprob"]), 5)] for t in (info.get("top_logprobs") or [])[:5]
               if "logprob" in t]
        client.publish(TOPIC_TOKENS, json.dumps({"n": self.n, "t": piece, "p": None if lp is None else round(math.exp(lp), 6), "top": top}))

    def end(self):
        client.publish(TOPIC_TOKENS, json.dumps({"end": True, "n": self.n}))


def facts():
    """The real numbers behind "how are you?": counters the robot kept, and the IMU if it works."""
    tilt = None
    if imu.working():
        pitch, roll = imu.tilt_degrees()
        tilt = max(abs(pitch), abs(roll))
    s = MEM.stats
    return {"uptime": MEM.uptime_text(), "commands": s["commands"], "refusals": s["refusals"], "steps": s["steps"],
            "degrees": s["degrees"], "falls": s["falls"], "tilt": tilt}


def fail(outcome):
    """A movement did not finish: say why, set the face, and tell the caller to stop the plan."""
    skills.face("idle" if outcome == "stopped" else "refuse")
    reply(FAIL_MESSAGES.get(outcome, outcome))
    status("fell: servos off" if outcome == "fell" else "idle")
    return outcome


def run_steps(steps):
    """Run a checked plan. Returns "ok", or the reason it stopped early. Every motion that finishes is remembered."""
    deadline = time.time() + skills.PLAN_TIMEOUT
    shown = False                                       # did this plan put a mood, scene or picture on the screen?
    for skill, args in steps:
        if stop_event.is_set():
            skills.face("idle")
            reply("Stopped.")
            status("idle")
            return "stopped"
        if time.time() > deadline:
            return fail("timeout")
        if skill == "led_text":
            status(f"showing '{args['text']}'")
            skills.face("idle")            # the face comes back after the message
            skills.run_led_text(args["text"], stop_event)
        elif skill in skills.GAIT_KIND:
            if args["asked"] > args["steps"]:
                reply(f"I can only take {skills.MAX_GAIT_STEPS} steps at a time, so I will do {args['steps']}.")
            status(f"{skill} {args['steps']} steps" + ("" if imu.working() else " (no IMU: fall guard is off)"))
            skills.face("walk")
            outcome = skills.run_gait(skill, args["steps"], stop_event)
            if outcome != "ok":
                return fail(outcome)
            MEM.add_motion((skill, {"steps": args["steps"], "asked": args["steps"]}))
        elif skill == "turn":
            status(f"turn {args['dir']} {args['deg']} degrees" + ("" if imu.working() else " (no IMU: counting steps, not measuring)"))
            skills.face("walk")
            outcome, turned = skills.turn_degrees(args["dir"], args["deg"], stop_event)
            if outcome != "ok":
                return fail(outcome)
            if round(turned) >= 1:
                MEM.add_motion(("turn", {"dir": args["dir"], "deg": round(turned)}))
        elif skill == "face":
            status(f"turning back to '{args['name']}'")
            skills.face("walk")
            outcome, turned = skills.face_heading(args["name"], stop_event)
            if outcome in ("unknown", "noimu"):
                skills.face("refuse")
                reply(f"I don't have a heading called '{args['name']}'." if outcome == "unknown" else skills.NO_IMU)
                status("idle")
                return "ok"
            if outcome != "ok":
                return fail(outcome)
            if round(turned) >= 1:
                MEM.add_motion(("turn", {"dir": "left" if turned >= 0 else "right", "deg": round(abs(turned))}))
        elif skill == "mark":
            skills.face("idle")
            if skills.mark_heading(args["name"]):
                reply(f"Remembered this heading as '{args['name']}'.")
            else:
                skills.face("refuse")
                reply(skills.NO_IMU)
                status("idle")
                return "ok"
        elif skill == "move":
            status(f"move {args['name']}")
            skills.face("walk")
            outcome = skills.run_move(args["name"], stop_event)
            if outcome != "ok":
                return fail(outcome)
        elif skill == "mood":
            shown = True
            status(f"mood {args['name']}")
            display.mood(args["name"], 0 if args["name"] == "idle" else -1)
        elif skill == "scene":
            shown = True
            status(f"scene {args['name']}")
            display.scene(args["name"], 12)
        elif skill == "art":
            shown = True
            status(f"drawing {args['name']}")
            display.draw(args["name"], 10)
        elif skill == "status":
            skills.face("happy")
            reply(personality.status_report(facts()))
        elif skill in ("report_yaw", "report_tilt"):
            text = skills.report_yaw() if skill == "report_yaw" else skills.report_tilt()
            skills.face("idle")
            reply(text)
            if text == skills.NO_IMU:  # a failed measurement is not a finished job
                skills.face("refuse")
                status("idle")
                return "ok"
        elif skill == "say_done":
            if not shown:
                skills.face("happy")
            reply("I am done")
            status("idle")
        elif skill == "unsupported":
            MEM.stats["refusals"] += 1
            skills.face("refuse")
            reply(args.get("text") or personality.refusal(args["reason"], skills.REFUSALS))
            status("idle")
    return "ok"


def handle(command):
    stop_event.clear()
    status(f"received: {command}")
    MEM.stats["commands"] += 1
    if servo_command(command):
        return

    if personality.is_status(command):     # "how are you?": answered from real counters, no model needed
        skills.face("happy")
        reply(personality.status_report(facts()))
        status("idle")
        return

    chat = personality.quick(command)      # name, greetings, dials: answered instantly, no model needed
    if chat:
        skills.face(chat[1])
        reply(chat[0])
        status("idle")
        return

    status("thinking")
    skills.face("think")
    notes = []
    try:
        if USE_LLM:
            feed = TokenFeed(command)
            try:
                result = brain.plan_with_llm(command, list(skills.TUNING.get("moves", {})), on_token=feed.add,
                                             arts=display.art_names())
            finally:
                feed.end()
        else:
            result = brain.plan_with_rules(command)
        raw = str(result.get("raw", "(rules, no model)"))
        status("raw: " + raw)                                       # what the model wrote, before any checking
        if raw.startswith("(blocked before the model"):
            MEM.stats["blocked"] += 1
            status("guard: " + raw.strip("()"))
        steps = skills.validate(result, command, notes)
    except ValueError as exc:                                       # the checker said no: nothing runs
        MEM.stats["blocked"] += 1
        status(f"guard: rejected ({exc})")
        reply("Sorry, I could not work out a safe plan for that.")
        skills.face("refuse")
        status("idle")
        return
    except Exception as exc:
        status(f"error: {exc}")
        reply("Sorry, I could not work out a safe plan for that.")
        skills.face("refuse")
        status("idle")
        return
    for note in notes:                                              # what the checker changed
        status("guard: " + note)
    status("plan: " + json.dumps(steps))

    MEM.begin_plan()
    outcome = run_steps(steps)
    MEM.end_plan(outcome)
    MEM.recent.append((command, outcome))


# ---------------------------------------------------------------- reactions to being handled
def react(kind):
    """The robot says something about being picked up, shaken, put down or tipped over. Face and chat only: no motors."""
    MEM.stats["reactions"] += 1
    note_activity()                                     # wake up first, then show the reaction
    skills.face({"pickup": "surprised", "putdown": "happy", "shake": "dizzy", "tipped": "sad"}[kind], 6)
    status(f"reaction: {kind}")
    reply(personality.reaction(kind))


def reactions():
    """Watches the IMU while the robot is idle. Picked up = being moved for half a second; put down = still for a
    second afterwards; shaken = three hard gyro spikes within 1.5 s; tipped = tilted past 50 degrees for 1.5 s."""
    held = False
    moving_since = quiet_since = tip_since = None
    spikes = []
    last_any, last_kind = 0.0, {}

    def fire(kind, now):
        nonlocal last_any
        if now - last_any < 1.5 or now - last_kind.get(kind, 0) < 20:
            return
        last_any = last_kind[kind] = now
        react(kind)

    while True:
        time.sleep(0.2)
        now = time.time()
        if busy.is_set() or not commands.empty() or not imu.working():
            held, moving_since, quiet_since, tip_since, spikes = False, None, None, None, []
            continue
        dev, gyro = imu.activity()
        pitch, roll = imu.tilt_degrees()
        moving = dev > 0.25 or gyro > 60
        if gyro > 300:
            spikes = [t for t in spikes if now - t < 1.5] + [now]
            if len(spikes) >= 3:
                held, spikes = True, []                 # a shake counts as being held, so no extra "picked up"
                fire("shake", now)
        if moving:
            quiet_since = None
            moving_since = moving_since or now
            if not held and now - moving_since > 0.5:
                held = True
                fire("pickup", now)
        else:
            moving_since = None
            if held:
                quiet_since = quiet_since or now
                if now - quiet_since > 1.0:
                    held, quiet_since = False, None
                    fire("putdown", now)
        if max(abs(pitch), abs(roll)) > 50 and not moving:
            tip_since = tip_since or now
            if now - tip_since > 1.5:
                tip_since = None
                fire("tipped", now)
        else:
            tip_since = None


SLEEP_AFTER = int(os.environ.get("SLEEP_AFTER", "180"))     # seconds of quiet before CLARS nods off (the face goes sleepy)
last_activity = time.time()
asleep = False


def note_activity():
    """Something happened (a command, a reaction): reset the sleep timer and wake up if asleep."""
    global last_activity, asleep
    last_activity = time.time()
    if asleep:
        asleep = False
        skills.face("idle")


def sleepy_watch():
    global asleep
    while True:
        time.sleep(5)
        if not asleep and not busy.is_set() and commands.empty() and time.time() - last_activity > SLEEP_AFTER:
            asleep = True
            skills.face("sleepy", 0)


def worker():
    while True:
        command = commands.get()
        note_activity()
        busy.set()
        try:
            handle(command)
        except Exception as exc:
            status(f"error: {exc}")
        finally:
            busy.clear()


def on_connect(client, userdata, flags, reason_code, properties=None):
    print(f"Connected to {MQTT_HOST}:{MQTT_PORT} (rc={reason_code})", flush=True)
    client.subscribe(TOPIC_CMD)
    status("idle")


def on_message(client, userdata, msg):
    command = msg.payload.decode("utf-8", errors="replace").strip()
    print(f"[{msg.topic}] {command}", flush=True)
    # Safety first: "stop" never goes through the model.
    if command.lower() in ("stop", "halt", "freeze"):
        stop_event.set()
        skills.emergency_stop()
        skills.face("idle")
        status("stop requested")
        return
    commands.put(command)


def warm_up():
    """Run one throw-away request at start-up so the model has already processed its long prompt (this is what
    makes the first real command slow). Commands that arrive meanwhile simply wait their turn."""
    if not USE_LLM:
        return
    started = time.time()
    status("warming up the model (about a minute)")
    try:
        brain.plan_with_llm("show hi on the display")
        status(f"model ready ({time.time() - started:.0f} s)")
    except Exception as exc:
        status(f"warm-up failed: {exc}")


def boot_banner():
    """Show the robot's name on the display once the sketch is answering (the face comes back after it)."""
    for _ in range(30):
        try:
            Bridge.call("show_text", "CLARS")
            return
        except Exception:
            time.sleep(1)


threading.Thread(target=worker, daemon=True).start()
threading.Thread(target=boot_banner, daemon=True).start()
threading.Thread(target=reactions, daemon=True).start()
threading.Thread(target=sleepy_watch, daemon=True).start()
threading.Thread(target=skills.apply_tuning, daemon=True).start()   # gait numbers from tuning.json -> the sketch
threading.Thread(target=warm_up, daemon=True).start()
imu.start()
client.on_connect = on_connect
client.on_message = on_message
# Connect in the background and keep retrying: the app must stay up (servos, IMU, stop) even if the
# network or the broker is down, and reconnect by itself when it comes back.
client.reconnect_delay_set(min_delay=1, max_delay=30)
client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=30)
client.loop_start()

print(f"CLARS (ME193 walker) ready (USE_LLM={USE_LLM}), listening on '{TOPIC_CMD}'", flush=True)
App.run()
