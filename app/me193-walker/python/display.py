"""The OLED: moods (faces), scenes (matrix rain, starfield, ...), drawings and pictures. The sketch does the drawing;
this module only sends it names, short drawing programs or a 128x64 bitmap. Nothing here can move a servo.

Drawing programs (see the sketch's drawProg): ops separated by ';', pixels 0..127 across and 0..63 down:
  p x y | l x0 y0 x1 y1 | h x y len | v x y len | r x y w h | R x y w h (filled) | o x y w h rad | O x y w h rad (filled)
  c x y r | C x y r (filled) | e x y rx ry | E x y rx ry (filled) | T x0 y0 x1 y1 x2 y2 (filled triangle)
  k 0|1 (draw colour, 0 erases) | t x y size text   (size 1 small, 2 medium, 3 big)
Pictures made in mission control's OLED studio are stored in oled_art.json next to this file: {name: {"hex": <2048 hex digits>}}.
"""
import json
import re
from pathlib import Path

from arduino.app_utils import Bridge

import brain

MOODS = brain.MOOD_NAMES              # what the model may ask for with "mood <name>"
ALL_FACES = MOODS + ["think", "walk", "refuse"]
SCENES = brain.SCENE_NAMES
ART_FILE = Path(__file__).parent / "oled_art.json"
NAME_OK = re.compile(r"^[a-z][a-z0-9]{0,11}$")
PROG_OK = re.compile(r"^[A-Za-z0-9 .,;:!?'+\-]{1,700}$")

# Built-in drawings, written as drawing programs.
BUILTIN = {
    "heart": "C 50 24 12; C 78 24 12; T 39 31 89 31 64 58",
    "smiley": "c 64 32 28; C 52 24 4; C 76 24 4; l 46 40 54 48; l 54 48 74 48; l 74 48 82 40",
    "star": "l 64 6 81 57; l 81 57 37 25; l 37 25 91 25; l 91 25 47 57; l 47 57 64 6",
    "arrow": "R 18 26 62 12; T 80 12 80 52 112 32",
    "house": "T 28 30 100 30 64 6; r 36 30 56 28; R 58 44 14 14; R 44 38 8 8; R 76 38 8 8",
    "check": "l 28 34 52 56; l 29 34 53 56; l 30 34 54 56; l 31 34 55 56; l 52 56 104 10; l 53 56 105 10; l 54 56 106 10; l 55 56 107 10",
    "cross": "l 38 8 90 56; l 39 8 91 56; l 40 8 92 56; l 90 8 38 56; l 91 8 39 56; l 92 8 40 56",
    "sun": "C 64 32 13; l 64 4 64 12; l 64 52 64 60; l 30 32 42 32; l 86 32 98 32; l 40 8 47 15; l 81 49 88 56; l 88 8 81 15; l 47 49 40 56",
    "note": "C 44 50 9; R 52 10 4 40; l 56 10 84 18; l 56 16 84 24; l 84 18 84 34; C 76 38 7",
    "tars": "r 24 4 80 56; l 50 4 50 60; l 78 4 78 60; l 24 32 104 32; R 28 8 18 20; R 82 36 18 20",
    "robot": "o 30 14 68 42 6; C 52 32 6; C 76 32 6; R 50 46 28 3; l 64 14 64 6; C 64 4 3; R 22 24 6 16; R 100 24 6 16",
    "clars": "t 39 40 3 CLARS; l 20 46 108 46; l 20 50 108 50",
}
assert sorted(BUILTIN) == sorted(brain.BUILTIN_ART_NAMES), "brain.BUILTIN_ART_NAMES and display.BUILTIN must list the same pictures"


def load_art():
    try:
        data = json.loads(ART_FILE.read_text())
        return {k: v for k, v in data.items() if NAME_OK.match(k) and k not in BUILTIN
                and isinstance(v, dict) and re.fullmatch(r"[0-9a-fA-F]{2048}", str(v.get("hex", "")))}
    except Exception:
        return {}


def art_names():
    """Every picture the model may ask for: the built-in drawings and the ones saved from the studio."""
    return brain.BUILTIN_ART_NAMES + sorted(load_art())


def mood(name, secs=-1):
    """A face: one of ALL_FACES. secs < 0 = the default hold, 0 = stay until changed."""
    if name not in ALL_FACES:
        return False
    try:
        return bool(Bridge.call("set_face_for", name, int(secs)))
    except Exception:
        return False


def scene(name, secs=10):
    if name != "off" and name not in SCENES:
        return False
    try:
        return bool(Bridge.call("set_scene", name, int(secs)))
    except Exception:
        return False


def program(text, secs=8):
    """Show a drawing program (checked here and again in the sketch)."""
    if not PROG_OK.match(text or ""):
        return False
    try:
        return bool(Bridge.call("draw_prog", text, int(secs)))
    except Exception:
        return False


def bitmap(hex_digits, secs=10):
    """Show a 128x64 picture: 2048 hex digits = 1024 bytes, 16 bytes per row, lowest bit first (XBM)."""
    if not re.fullmatch(r"[0-9a-fA-F]{2048}", hex_digits or ""):
        return False
    try:
        for i in range(0, 2048, 128):                       # 64 bytes per call keeps every message small
            if not Bridge.call("canvas_set", i // 2, hex_digits[i:i + 128]):
                return False
        return bool(Bridge.call("canvas_show", int(secs)))
    except Exception:
        return False


def draw(name, secs=8):
    """A built-in drawing or a picture saved from the studio, by name."""
    if name in BUILTIN:
        return program(BUILTIN[name], secs)
    art = load_art().get(name)
    return bitmap(art["hex"], secs) if art else False
