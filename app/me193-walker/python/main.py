"""ME193 walker: MQTT command -> LLM -> validator -> skills -> MQTT reply.

Topics:  ME193/q/jude/cmd (in)   ME193/q/jude (replies)   ME193/q/jude/status (what I'm doing)
Set USE_LLM = False to test the plumbing without the model.
"""
import json
import os
import queue
import threading

import paho.mqtt.client as mqtt
from arduino.app_utils import *

import brain
import skills
from imu import imu

MQTT_HOST = os.environ.get("MQTT_HOST", "test.mosquitto.org")
MQTT_PORT = 1883
BASE = "ME193/q/jude"
TOPIC_CMD = f"{BASE}/cmd"
TOPIC_REPLY = BASE
TOPIC_STATUS = f"{BASE}/status"
USE_LLM = os.environ.get("USE_LLM", "1") == "1"

commands = queue.Queue()
stop_event = threading.Event()
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)


def status(text):
    print("status:", text, flush=True)
    client.publish(TOPIC_STATUS, text)


def reply(text):
    print("reply:", text, flush=True)
    client.publish(TOPIC_REPLY, text)


def handle(command):
    stop_event.clear()
    status(f"received: {command}")

    status("thinking")
    try:
        result = brain.plan_with_llm(command) if USE_LLM else brain.plan_with_rules(command)
        steps = skills.validate(result, command)
    except Exception as exc:
        status(f"error: {exc}")
        reply("Sorry, I could not work out a safe plan for that.")
        status("idle")
        return
    status("plan: " + json.dumps(steps))

    for skill, args in steps:
        if stop_event.is_set():
            reply("Stopped.")
            return
        if skill == "led_text":
            status(f"showing '{args['text']}'")
            skills.run_led_text(args["text"], stop_event)
        elif skill in skills.GAIT_KIND:
            if args["asked"] > args["steps"]:
                reply(f"I can only take {skills.MAX_GAIT_STEPS} steps at a time, so I will do {args['steps']}.")
            status(f"{skill} {args['steps']} steps" + ("" if imu.working() else " (no IMU: fall guard is off)"))
            outcome = skills.run_gait(skill, args["steps"], stop_event)
            if outcome != "ok":
                messages = {
                    "stopped": "Stopped.",
                    "fell": "I think I fell over, so I turned my servos off.",
                    "busy": "I am still moving, so I could not start that.",
                    "timeout": "That took too long, so I stopped.",
                }
                reply(messages[outcome])
                status("idle" if outcome != "fell" else "fell: servos off")
                return
        elif skill in ("report_yaw", "report_tilt"):
            text = skills.report_yaw() if skill == "report_yaw" else skills.report_tilt()
            reply(text)
            if text == skills.NO_IMU:  # a failed measurement is not a finished job
                status("idle")
                return
        elif skill == "say_done":
            reply("I am done")
            status("idle")
        elif skill == "unsupported":
            reply(skills.REFUSALS[args["reason"]])
            status("idle")


def worker():
    while True:
        command = commands.get()
        try:
            handle(command)
        except Exception as exc:
            status(f"error: {exc}")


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
        status("stop requested")
        return
    commands.put(command)


threading.Thread(target=worker, daemon=True).start()
imu.start()
client.on_connect = on_connect
client.on_message = on_message
client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
client.loop_start()

print(f"ME193 walker ready (USE_LLM={USE_LLM}), listening on '{TOPIC_CMD}'", flush=True)
App.run()
