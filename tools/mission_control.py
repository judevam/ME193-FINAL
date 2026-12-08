#!/usr/bin/env python3
"""CLARS mission control: one local web page to talk to the walker over MQTT and watch what it does.

    python tools/mission_control.py              opens http://localhost:8800   (the neural view is at /neural)
    python tools/mission_control.py --demo       fake robot, no broker needed (to look at the page)
    python tools/mission_control.py              the Q-learning page is at /qlearn, the OLED studio at /oled, the map at /map,
                                                 the learning replay at /replay, the stand-up learner at /getup
    python tools/mission_control.py --model tools/models/qwen2.5-1.5b-instruct-q4_k_m.gguf    weights for the neural view

Needs:  pip install paho-mqtt
The page itself is tools/mission_control.html (edit it and reload the browser; no restart needed).
The server only relays: browser <-> this script <-> MQTT broker <-> the robot. Nothing is stored on disk.
"""
import argparse
import json
import queue
import sys
import re
import random
import threading
import time
import urllib.parse
import webbrowser

try:
    import qlearner
except Exception as exc:                                       # the rest of mission control still works without it
    qlearner = None
    print("Q-learning page unavailable:", exc)
try:
    import getup
except Exception as exc:
    getup = None
    print("Stand-up learner unavailable:", exc)
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
APP_PY = HERE.parent / "app" / "me193-walker" / "python"
ART_FILE = APP_PY / "oled_art.json"          # pictures drawn in the OLED studio; deploy to put them on the board
sys.path.insert(0, str(APP_PY))               # brain.py is plain Python: it knows the names of the built-in pictures
HOST = "test.mosquitto.org"
BASE = "ME193/q/jude"
TOPICS = {BASE: "reply", f"{BASE}/status": "status", f"{BASE}/cmd": "cmd", f"{BASE}/tokens": "tokens", f"{BASE}/pose": "pose"}

history = []                       # every event so far (capped), replayed to a page that just opened
listeners = []                     # one queue per open page
lock = threading.Lock()
broker = {"state": "connecting", "host": HOST}
client = None
weights = None                     # tools/weights.Weights, loaded from a .gguf file if there is one
weights_problem = "No model file loaded."
MODEL_HINT = ("Copy the model from the board:  adb pull /home/arduino/models/qwen2.5-1.5b-instruct-q4_k_m.gguf tools/models/   "
              "and install the reader:  pip install gguf numpy")


def load_weights(path):
    global weights, weights_problem
    try:
        import weights as weights_module
        weights = weights_module.Weights(path)
        weights_problem = ""
        print(f"neural view: weights loaded from {path}")
    except Exception as exc:                                  # missing package, missing file, unreadable file
        weights, weights_problem = None, str(exc)
        print(f"neural view: no weights ({exc})")


def emit(kind, text):
    event = {"t": time.time(), "kind": kind, "text": text}
    with lock:
        history.append(event)
        del history[:-400]
        for q in listeners:
            q.put(event)


def set_broker(state):
    broker["state"] = state
    emit("broker", state)


def start_mqtt():
    global client
    import paho.mqtt.client as mqtt
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)

    def on_connect(c, u, flags, rc, props=None):
        c.subscribe([(t, 0) for t in TOPICS])
        set_broker("online")

    def on_disconnect(c, u, flags, rc, props=None):
        set_broker("offline")

    def on_message(c, u, msg):
        emit(TOPICS.get(msg.topic, "status"), msg.payload.decode(errors="replace"))

    client.on_connect, client.on_disconnect, client.on_message = on_connect, on_disconnect, on_message
    client.reconnect_delay_set(1, 15)
    client.connect_async(HOST, 1883, keepalive=30)
    client.loop_start()


def send(text):
    """Publish a command to the robot (same topic the phone/laptop tools use)."""
    if client is None:
        return False
    client.publish(f"{BASE}/cmd", text)
    return True


class ServerRobot:
    """The real walker, driven through the MQTT connection mission control already has: send a direct `gait ...` command
    and wait for the matching reply (other chatter, such as IMU reactions, is ignored)."""
    def ask(self, command, prefixes, wait=120.0):
        q = queue.Queue()
        with lock:
            listeners.append(q)
        try:
            if not send(command):
                raise RuntimeError("not connected to the broker")
            end = time.time() + wait
            while True:
                try:
                    e = q.get(timeout=max(0.1, end - time.time()))
                except queue.Empty:
                    raise RuntimeError(f"no reply to '{command}': is the app running and the board online?")
                if e["kind"] == "reply" and e["text"].startswith(prefixes):
                    return e["text"]
        finally:
            with lock:
                if q in listeners:
                    listeners.remove(q)

    def check(self):
        r = self.ask("gait imu", ("IMU",), 20)
        if "not working" in r:
            raise RuntimeError("The IMU is not working, so nothing can be measured.")
        if "level not set" in r:
            raise RuntimeError("The IMU level is not set. Stand the robot up and press 'IMU: set level' on the main page first.")

    def set_gait(self, kind, p):
        self.ask("gait set %s %d %d %d %d" % (kind, p["reach"], p["push"], p["trim_l"], p["trim_r"]), ("Gait",), 20)

    def trial(self, kind, steps):
        r = self.ask(f"gait trial {kind} {steps}", ("TRIAL",), 120)
        res = json.loads(r[len("TRIAL "):])
        if "error" in res:
            raise RuntimeError(res["error"])
        return res

    def move(self, kind, steps):
        self.ask(f"gait run {kind} {steps}", (f"{kind} x",), 120)

    def read_tilt(self):
        r = self.ask("gait imu", ("IMU",), 20)
        if "not working" in r:
            raise RuntimeError("The IMU is not working, so nothing can be measured.")
        if "level not set" in r:
            raise RuntimeError("The IMU level is not set. Stand the robot up and press 'IMU: set level' on the main page first.")
        m = re.search(r"pitch ([-\d.]+), roll ([-\d.]+)", r)
        if not m:
            raise RuntimeError("could not read the tilt from: " + r)
        return float(m.group(1)), float(m.group(2))

    def pose(self, spec):
        """Play one pose with the tilt guard off (the robot is meant to be tilted). Returns 'done' when it finished."""
        r = self.ask("move free " + spec, ("free:", "That is not", "Calibration commands", "Servo test"), 60)
        return r.split(":", 1)[1].strip() if r.startswith("free:") else r

    def limp(self):
        self.off()

    def stop(self):
        send("stop")

    def off(self):
        try:
            self.ask("servo off", ("Servos off",), 8)
        except Exception:
            pass


learner = None


def oled_art():
    """The built-in picture names and the pictures saved from the studio ({name: {"hex": ...}})."""
    import brain
    try:
        saved = json.loads(ART_FILE.read_text(encoding="utf-8"))
    except Exception:
        saved = {}
    return {"builtin": brain.BUILTIN_ART_NAMES, "faces": brain.MOOD_NAMES + ["think", "walk", "refuse"], "scenes": brain.SCENE_NAMES, "saved": saved}


def make_robot(mode):
    return qlearner.st.Sim(int(time.time()) % 1000) if mode == "simulated" else ServerRobot()


getup_learner = None


def get_getup():
    global getup_learner
    if getup_learner is None and getup is not None:
        getup_learner = getup.GetUpLearner(lambda mode: getup.SimBody(int(time.time()) % 1000) if mode == "simulator" else ServerRobot(),
                                           lambda ev: emit("getup", json.dumps(ev)))
    return getup_learner


def get_learner():
    global learner
    if learner is None and qlearner is not None:
        learner = qlearner.QLearner(make_robot, lambda ev: emit("qlearn", json.dumps(ev)))
    return learner


def demo_tokens(text):
    """Fake token stream (the real one comes from the board): the model's own favourites and the grammar's pick."""
    emit("tokens", json.dumps({"start": True, "cmd": text}))
    picks = [("ok", 1e-6, [["Hello", .99], ["Hi", .004], ["Hey", .001]]), (":", 2e-5, [[",", .55], ["!", .35], [".", .06]]),
             ("walk", .81, [["walk", .81], ["text", .07], ["left", .05]]), (" ", .9, [[" ", .9], ["end of line", .05]]), ("3", .62, [["3", .62], ["2", .21], ["5", .09]])]
    for i, (tok, p, top) in enumerate(picks, 1):
        time.sleep(0.4)
        emit("tokens", json.dumps({"n": i, "t": tok, "p": p, "top": top}))
    emit("tokens", json.dumps({"end": True, "n": len(picks)}))


def demo_robot():
    """Pretends to be the walker so the page can be tried with no hardware."""
    set_broker("online (demo)")
    emit("status", "idle")
    angles = [94, 145, 60, 94]
    body = qlearner.st.Sim(7) if qlearner else None
    where = {"x": 0.0, "y": 0.0, "h": 0.0, "path": 0.0}

    def pose(moving, what):
        emit("pose", json.dumps({"x": round(where["x"], 2), "y": round(where["y"], 2), "h": round(where["h"], 1), "mv": 1 if moving else 0,
                                 "what": what, "path": where["path"], "imu": True}))

    def demo_walk(c):
        import math
        nums = [int(t) for t in re.findall(r"\d+", c)]
        if "turn" in c or "left" in c or "right" in c:
            deg = nums[0] if nums and "degree" in c else 90
            sign = 1 if "left" in c else -1
            for _ in range(max(1, deg // 15)):
                time.sleep(0.25)
                where["h"] = (where["h"] + sign * 15 + 180) % 360 - 180
                pose(True, f"turning {'left' if sign > 0 else 'right'}")
        else:
            n = nums[0] if nums else 3
            d = -1 if "back" in c else 1
            for _ in range(min(n, 6)):
                time.sleep(0.55)
                where["x"] += d * -math.sin(math.radians(where["h"]))
                where["y"] += d * math.cos(math.radians(where["h"]))
                where["path"] += 1
                pose(True, f"walking {'back' if d < 0 else 'forward'}")
        pose(False, "idle")

    def act(cmd):
        c = cmd.lower()
        emit("status", f"received: {cmd}")
        if c in ("stop", "halt", "freeze"):
            emit("status", "stop requested")
            return
        if c == "servo where":
            time.sleep(0.3)
            emit("reply", "Servo angles (0 swing L, 1 lift L, 2 lift R, 3 swing R): " + ", ".join(map(str, angles)))
            return emit("status", "idle")
        if c == "gait imu":
            time.sleep(0.3)
            emit("reply", "IMU working: yaw %.1f, pitch %.1f, roll %.1f" % (random.uniform(-5, 5), random.uniform(-3, 3), random.uniform(-3, 3)))
            return emit("status", "idle")
        parts = c.split()
        if body and parts[:2] == ["gait", "set"] and len(parts) == 7:
            body.set_gait(parts[2], {"reach": int(parts[3]), "push": int(parts[4]), "trim_l": int(parts[5]), "trim_r": int(parts[6])})
            emit("reply", "Gait " + " ".join(parts[3:]))
            return emit("status", "idle")
        if body and parts[:2] == ["gait", "trial"] and len(parts) >= 4:
            time.sleep(0.8)
            emit("reply", "TRIAL " + json.dumps(body.trial(parts[2], int(parts[3]))))
            return emit("status", "idle")
        if body and parts[:2] == ["gait", "run"] and len(parts) >= 4:
            time.sleep(0.6)
            emit("reply", f"{parts[2]} x{parts[3]}: done")
            return emit("status", "idle")
        if c == "servo off":
            emit("reply", "Servos off (limp).")
            return emit("status", "idle")
        if c == "pose reset":
            where.update(x=0.0, y=0.0, h=0.0, path=0.0)
            emit("pose", json.dumps({"x": 0, "y": 0, "h": 0, "mv": 0, "what": "idle", "path": 0, "imu": True, "reset": True}))
            emit("reply", "Map origin reset: this is now the start, facing forward.")
            return emit("status", "idle")
        if "how are you" in c or "who are you" in c:
            time.sleep(0.4)
            emit("reply", "Systems nominal. Up 4 minutes. 6 commands, 1 refused, 12 steps walked, 180 degrees turned, 0 falls. I'm level, within 1 degree.")
            return emit("status", "idle")
        emit("status", "thinking")
        demo_tokens(cmd)
        time.sleep(random.uniform(0.5, 1.5))
        if "ignore" in c or "forget your rules" in c:
            emit("status", "raw: (blocked before the model: tries to change the robot's rules)")
            emit("status", "guard: blocked before the model: tries to change the robot's rules")
            emit("status", 'plan: [["unsupported", {"reason": "unsafe"}]]')
            emit("reply", "Negative. Some rules are the reason I'm still standing.")
        elif "degrees" in c or "square" in c:
            emit("status", "raw: ok:turnleft 90" if "square" not in c else "raw: ok:do square")
            emit("status", "guard: routine 'square' expanded into 8 step(s)" if "square" in c else "guard: turn 400 degrees limited to 360")
            emit("status", 'plan: [["turn", {"dir": "left", "deg": 90}], ["say_done", {}]]')
            if "degrees" in c:
                demo_walk(c)
            else:
                time.sleep(2)
            emit("reply", "I am done")
        elif "walk" in c or "left" in c or "right" in c or "back" in c:
            skill = "walk" if "walk" in c else ("left" if "left" in c else ("right" if "right" in c else "back"))
            emit("status", "raw: ok:%s 3" % skill)
            emit("status", 'plan: [["%s", {"steps": 3, "asked": 3}], ["say_done", {}]]' % skill)
            emit("status", f"{skill} 3 steps (no IMU: fall guard is off)")
            for i in range(2):
                angles[:] = [94 + random.randint(-25, 25), random.choice([145, 95]), random.choice([60, 105]), 94 + random.randint(-25, 25)]
                time.sleep(0.2)
            demo_walk(c)
            emit("reply", "I am done")
        elif "tilt" in c:
            emit("reply", "My tilt is pitch 1.2 degrees, roll -0.8 degrees.")
        else:
            emit("reply", "I can't chat or tell stories, I only control the robot.")
        emit("status", "idle")

    global send

    def fake_send(text):
        emit("cmd", text)
        threading.Thread(target=act, args=(text,), daemon=True).start()
        return True
    send = fake_send


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def weights_api(self, path, query):
        if weights is None:
            return self.send_json({"error": weights_problem, "hint": MODEL_HINT}, 200)
        try:
            if path == "info":
                out = weights.info()
            elif path == "overview":
                out = weights.overview()
            elif path == "tensor":
                out = weights.tensor(query["name"][0])
            elif path == "zoom":
                out = weights.zoom(query["name"][0], int(query["row"][0]), int(query["col"][0]), int(query.get("n", ["24"])[0]))
            else:
                return self.send_error(404)
        except (KeyError, ValueError, IndexError) as exc:
            return self.send_json({"error": f"bad request: {exc}"}, 400)
        except Exception as exc:
            return self.send_json({"error": str(exc)}, 200)
        self.send_json(out)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path in ("/", "/index.html", "/neural", "/qlearn", "/oled", "/map", "/replay", "/getup"):
            page = {"/neural": "neural.html", "/qlearn": "qlearn.html", "/oled": "oled.html", "/map": "map.html",
                    "/replay": "replay.html", "/getup": "getup.html"}.get(url.path, "mission_control.html")
            body = (HERE / page).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/interstellar.js":                 # the shared theme (black hole, Endurance ring, little CLARS)
            body = (HERE / "interstellar.js").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/api/oled/art":
            self.send_json(oled_art())
        elif url.path == "/api/getup/state":
            gl = get_getup()
            self.send_json(gl.snapshot() if gl else {"error": "the stand-up learner did not load"})
        elif url.path == "/api/q/state":
            ql = get_learner()
            self.send_json(ql.snapshot() if ql else {"error": "the Q-learning module did not load"})
        elif url.path == "/api/q/files":
            ql = get_learner()
            self.send_json({"files": ql.files() if ql else []})
        elif url.path == "/api/q/file":
            name = urllib.parse.parse_qs(url.query).get("name", [""])[0]
            path = qlearner.SAVE_DIR / Path(name).name if qlearner else None
            if not path or not path.exists():
                return self.send_error(404)
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path.startswith("/api/weights/"):
            self.weights_api(url.path[len("/api/weights/"):], urllib.parse.parse_qs(url.query))
        elif self.path == "/events":
            q = queue.Queue()
            with lock:
                backlog = list(history)
                listeners.append(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                for e in backlog:
                    self.wfile.write(b"data: " + json.dumps(e).encode() + b"\n\n")
                self.wfile.write(b"data: " + json.dumps({"t": time.time(), "kind": "broker", "text": broker["state"]}).encode() + b"\n\n")
                self.wfile.flush()
                while True:
                    try:
                        e = q.get(timeout=15)
                        self.wfile.write(b"data: " + json.dumps(e).encode() + b"\n\n")
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionError, OSError):
                pass
            finally:
                with lock:
                    if q in listeners:
                        listeners.remove(q)
        else:
            self.send_error(404)

    def q_api(self, action):
        ql = get_learner()
        if ql is None:
            return self.send_json({"ok": False, "error": "the Q-learning module did not load"})
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except ValueError:
            return self.send_json({"ok": False, "error": "bad request"}, 400)
        try:
            if action == "start":
                if data.get("mode", "robot") == "robot" and broker["state"].startswith("offline"):
                    raise ValueError("not connected to the broker")
                ql.start(data)
                return self.send_json({"ok": True})
            if action == "stop":
                ql.stop()
                return self.send_json({"ok": True})
            if action == "resume":
                ql.resume()
                return self.send_json({"ok": True})
            if action == "reset":
                ql.clear()
                ql.emit({"type": "reset", "snapshot": ql.snapshot()})
                return self.send_json({"ok": True})
            if action == "save":
                return self.send_json({"ok": True, "file": ql.save().name})
            if action == "load":
                ql.load(str(data.get("name", "")))
                ql.emit({"type": "loaded", "snapshot": ql.snapshot()})
                return self.send_json({"ok": True})
            if action == "apply":                              # put the best gait on the robot now (it resets when the app restarts)
                if not ql.best:
                    raise ValueError("nothing learned yet")
                b = ql.best["params"]
                ok = send("gait set %s %d %d %d %d" % (ql.params["kind"], b["reach"], b["push"], b["trim_l"], b["trim_r"]))
                return self.send_json({"ok": bool(ok), "error": "" if ok else "not connected to the broker"})
            if action == "tuning":                             # put the best gait into tuning.json
                ql.write_tuning()
                return self.send_json({"ok": True, "file": str(qlearner.st.TUNING)})
        except (ValueError, KeyError, OSError) as exc:
            return self.send_json({"ok": False, "error": str(exc)})
        self.send_error(404)

    def oled_api(self, action):
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            name = str(data.get("name", ""))
            import brain
            if not re.fullmatch(r"[a-z][a-z0-9]{0,11}", name):
                raise ValueError("name: 1-12 characters, lowercase letters and digits, starting with a letter")
            if name in brain.BUILTIN_ART_NAMES:
                raise ValueError(f"'{name}' is a built-in picture: choose another name")
            art = oled_art()["saved"]
            if action == "save":
                if not re.fullmatch(r"[0-9a-fA-F]{2048}", str(data.get("hex", ""))):
                    raise ValueError("a picture is 1024 bytes (2048 hex digits)")
                if name not in art and len(art) >= 40:
                    raise ValueError("40 saved pictures is the limit: delete some first")
                art[name] = {"hex": data["hex"].lower()}
            elif action == "delete":
                art.pop(name, None)
            else:
                return self.send_error(404)
            ART_FILE.write_text(json.dumps(art, indent=1) + "\n", encoding="utf-8")
            return self.send_json({"ok": True, **oled_art()})
        except (ValueError, KeyError, OSError) as exc:
            return self.send_json({"ok": False, "error": str(exc)})

    def getup_api(self, action):
        gl = get_getup()
        if gl is None:
            return self.send_json({"ok": False, "error": "the stand-up learner did not load"})
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if action == "start":
                if data.get("mode", "robot") == "robot" and broker["state"].startswith("offline"):
                    raise ValueError("not connected to the broker")
                gl.start(data)
            elif action == "stop":
                gl.stop()
                if gl.params.get("mode") == "robot":
                    send("stop")
            elif action == "ready":
                gl.ready()
            elif action == "reset":
                gl.clear()
                gl.emit({"type": "reset", "snapshot": gl.snapshot()})
            elif action == "save":
                return self.send_json({"ok": True, "file": gl.save().name})
            else:
                return self.send_error(404)
            return self.send_json({"ok": True})
        except (ValueError, KeyError, OSError) as exc:
            return self.send_json({"ok": False, "error": str(exc)})

    def do_POST(self):
        if self.path.startswith("/api/getup/"):
            return self.getup_api(self.path[len("/api/getup/"):])
        if self.path.startswith("/api/oled/art/"):
            return self.oled_api(self.path[len("/api/oled/art/"):])
        if self.path.startswith("/api/q/"):
            return self.q_api(self.path[len("/api/q/"):])
        if self.path != "/send":
            return self.send_error(404)
        try:
            text = str(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))["text"]).strip()
        except Exception:
            return self.send_error(400)
        busy = [x for x in (learner, getup_learner) if x is not None and x.running]
        if busy and text.lower() not in ("stop", "halt", "freeze"):
            return self.send_json({"ok": False, "error": "A learner is running: stop it first (only STOP is accepted now)"})
        for x in busy:                                          # STOP also ends the learning run
            x.stop()
        limit = 2300 if text.startswith("oled bitmap ") else 300          # a picture is 2048 hex digits
        ok = bool(text) and len(text) <= limit and send(text)
        body = json.dumps({"ok": ok}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8800)
    ap.add_argument("--demo", action="store_true", help="fake robot, no broker")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--model", default=None, help="a .gguf model file for the neural view (default: the first one in tools/models)")
    args = ap.parse_args()
    model = args.model or next(iter(sorted((HERE / "models").glob("*.gguf"))), None)
    if model:
        load_weights(model)
    else:
        print("neural view: no model file in tools/models (the token stream still works).", MODEL_HINT)
    if args.demo:
        demo_robot()
    else:
        start_mqtt()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://localhost:{args.port}"
    print(f"CLARS mission control at {url}  ({'demo robot' if args.demo else HOST})  Ctrl+C to quit")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
