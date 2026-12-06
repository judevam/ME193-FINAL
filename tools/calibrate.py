"""Interactive servo calibration for the CLARS walker (TARS-style). No language model involved.

    pip install paho-mqtt
    python tools\\calibrate.py

Move one servo at a time with the keyboard, mark the positions that matter, and the tool writes the
numbers into app/me193-walker/sketch/sketch.ino for you (then push the app and restart it).

It sends the robot's built-in "servo N <angle>" commands over MQTT (the app must be running, and
SERVO_TEST must be on in main.py). Each command moves a servo slowly, at most 15 degrees, and the other
servos are not touched. Keep legs off the ground and a hand near the servo battery.

Keys:
  0 1 2 3      choose a servo (0 swing L, 1 lift L, 2 lift R, 3 swing R)
  a / d        move -2 / +2 degrees          (or the left / right arrow)
  w / s        move +10 / -10 degrees        (or the up / down arrow)
  1-digit fine step:  , / .  move -1 / +1 degree
  u / l        mark LIFT UP (legs raised, rest) / LIFT DOWN (legs planted)      for servos 1 and 2
  c / f        mark swing CENTER / swing FORWARD (how far it should swing)       for servos 0 and 3
  m / x        mark the safe MINIMUM / MAXIMUM angle (the linkage must never go past these)
  p            show what you have marked and the constants it would write
  W            write the marked values into sketch.ino
  o            all servos off (limp)        space = stop        q = quit (servos off)
"""
import msvcrt
import re
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

HOST, BASE = "test.mosquitto.org", "ME193/q/jude"
SKETCH = Path(__file__).resolve().parent.parent / "app" / "me193-walker" / "sketch" / "sketch.ino"
LIMIT_MIN, LIMIT_MAX = 30, 150          # the sketch never goes outside this

replies = []
got = threading.Event()
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)


def on_message(c, u, msg):
    replies.append(msg.payload.decode(errors="replace"))
    got.set()


def send(command, wait=8.0):
    """Send one robot command and return its reply text (or None on timeout)."""
    replies.clear()
    got.clear()
    client.publish(f"{BASE}/cmd", command)
    if not got.wait(wait):
        return None
    time.sleep(0.05)
    return replies[-1]


# ----------------------------- results and writing the sketch -----------------------------
marks = {i: {} for i in range(4)}       # marks[servo]["up"|"down"|"center"|"forward"|"min"|"max"] = angle
angle = {i: None for i in range(4)}     # last known angle of each servo (None = limp / unknown)


def constants(m=None):
    """The sketch constants that can be computed from what has been marked: {name: C++ text}.
    m: marks per servo ({0: {...}, ...}); defaults to this tool's own marks."""
    out = {}
    m = marks if m is None else m
    # servo order: 0 swing L, 1 lift L, 2 lift R, 3 swing R   (arrays in the sketch are (left, right))
    LIFT, SWING = (1, 2), (0, 3)
    if all("up" in m[i] for i in LIFT):
        out["LIFT_UP"] = "const int LIFT_UP[2]   = {%d, %d};" % tuple(m[i]["up"] for i in LIFT)
    if all("down" in m[i] for i in LIFT):
        out["LIFT_DOWN"] = "const int LIFT_DOWN[2] = {%d, %d};" % tuple(m[i]["down"] for i in LIFT)
    if all("center" in m[i] for i in SWING):
        out["SWING_CENTER"] = "const int SWING_CENTER[2] = {%d, %d};" % tuple(m[i]["center"] for i in SWING)
    if all("center" in m[i] and "forward" in m[i] for i in SWING):
        amps = [abs(m[i]["forward"] - m[i]["center"]) for i in SWING]
        signs = [1 if m[i]["forward"] > m[i]["center"] else -1 for i in SWING]
        out["SWING_AMP"] = "const int SWING_AMP = %d;" % max(1, min(amps))
        out["SWING_SIGN"] = "const int SWING_SIGN[2] = {%d, %d};" % tuple(signs)
    if all("min" in m[i] and "max" in m[i] for i in range(4)):
        out["SERVO_LIM_MIN"] = "const int SERVO_LIM_MIN[4] = {%s};" % ", ".join(str(m[i]["min"]) for i in range(4))
        out["SERVO_LIM_MAX"] = "const int SERVO_LIM_MAX[4] = {%s};" % ", ".join(str(m[i]["max"]) for i in range(4))
    return out


def patch_sketch(path, consts):
    """Replace the matching 'const int NAME...;' lines in the sketch. Returns the names that were replaced."""
    text = path.read_text(encoding="utf-8")
    done = []
    for name, line in consts.items():
        pattern = re.compile(r"^const int %s\b[^;]*;" % name, re.M)
        text, n = pattern.subn(line.replace("\\", "\\\\"), text, count=1)
        if n:
            done.append(name)
    path.write_text(text, encoding="utf-8")
    return done


def show():
    names = {0: "swing L", 1: "lift L", 2: "lift R", 3: "swing R"}
    print("\n--- marked so far ---")
    for i in range(4):
        print(f"  servo {i} ({names[i]}): {marks[i] or 'nothing marked'}")
    c = constants()
    print("--- constants that would be written ---" if c else "--- nothing complete yet ---")
    for line in c.values():
        print("  " + line)
    print()


# ----------------------------------------- keyboard -----------------------------------------
def getkey():
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):                  # arrow keys come as two characters
        return {"K": "a", "M": "d", "H": "w", "P": "s"}.get(msvcrt.getwch(), "")
    return ch


def status_line(sel):
    a = angle[sel]
    print(f"\rservo {sel}: {'LIMP' if a is None else str(a) + ' deg':>8}   marks: {marks[sel] or '-'}" + " " * 20, end="", flush=True)


def move(sel, delta):
    if angle[sel] is None:
        start = input(f"\nServo {sel} is limp. Move its linkage by hand to a SAFE spot, then type the angle it is at "
                      f"(Enter = 90): ").strip()
        start = int(start) if start.lstrip("-").isdigit() else 90
        start = max(LIMIT_MIN, min(LIMIT_MAX, start))
        reply = send(f"servo {sel} {start}")
    else:
        reply = send(f"servo {sel} {'+' if delta >= 0 else '-'}{abs(delta)}")
    if reply is None:
        print("\n(no reply: is the app running and the board online?)")
        return
    m = re.search(r"at (\d+) degrees", reply) or re.search(r"holding at (\d+)", reply)
    if m:
        angle[sel] = int(m.group(1))
    else:
        print(f"\n{reply}")


def main():
    client.on_message = on_message
    client.connect(HOST, 1883, keepalive=30)
    client.subscribe(BASE)
    client.loop_start()
    print(__doc__)
    reply = send("servo where")
    if reply is None:
        sys.exit("No reply from the robot. Start the app and check the board's Wi-Fi, then try again.")
    print(reply)
    for i, a in enumerate(re.findall(r"off|\d+", reply.split(":", 1)[-1])):
        angle[i] = None if a == "off" else int(a)

    sel = 0
    status_line(sel)
    try:
        while True:
            k = getkey()
            if k in "0123" and k:
                sel = int(k)
            elif k == "a": move(sel, -2)
            elif k == "d": move(sel, +2)
            elif k == "w": move(sel, +10)
            elif k == "s": move(sel, -10)
            elif k == ",": move(sel, -1)
            elif k == ".": move(sel, +1)
            elif k in "ulcfmx" and k and angle[sel] is not None:
                key = {"u": "up", "l": "down", "c": "center", "f": "forward", "m": "min", "x": "max"}[k]
                marks[sel][key] = angle[sel]
            elif k == "p":
                print(); show()
            elif k == "W":
                c = constants()
                if not c:
                    print("\nNothing complete to write yet. Press p to see what is missing.")
                else:
                    print("\n" + "\n".join("  " + v for v in c.values()))
                    if input("Write these into sketch.ino? (y/n) ").strip().lower() == "y":
                        print("Written:", ", ".join(patch_sketch(SKETCH, c)) or "nothing matched")
                        print("Now push the app and restart it so the sketch rebuilds.")
            elif k == "o":
                send("servo off"); angle.update({i: None for i in range(4)})
            elif k == " ":
                send("stop")
            elif k in ("q", "\x03"):
                break
            status_line(sel)
    finally:
        print("\nTurning servos off...")
        send("servo off", wait=4)
        client.loop_stop()


if __name__ == "__main__":
    main()
