#!/usr/bin/env python3
"""Send one command to the robot over MQTT and print every reply/status until it goes idle.

Usage:  python tools/mqtt_test.py "show hi on the display"
Needs:  pip install paho-mqtt
"""
import sys
import threading
import time

import paho.mqtt.client as mqtt

HOST = "test.mosquitto.org"
BASE = "ME193/q/jude"
command = " ".join(sys.argv[1:]) or "show hi on the display"
done = threading.Event()
start = time.time()
sent = False


def on_connect(client, userdata, flags, reason_code, properties=None):
    client.subscribe([(BASE, 0), (f"{BASE}/status", 0)])


def on_subscribe(client, userdata, mid, reason_codes, properties=None):
    global sent
    if not sent:
        sent = True
        print(f"-> {command!r}")
        client.publish(f"{BASE}/cmd", command)


def on_message(client, userdata, msg):
    text = msg.payload.decode(errors="replace")
    kind = "reply " if msg.topic == BASE else "status"
    print(f"{time.time() - start:5.1f}s {kind}: {text}")
    if msg.topic == BASE:
        done.set()


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_subscribe = on_subscribe
client.on_message = on_message
client.connect(HOST, 1883, keepalive=30)
client.loop_start()
if not done.wait(timeout=90):
    print("no reply within 90 s")
time.sleep(1.5)  # catch the trailing "idle" status
client.loop_stop()
