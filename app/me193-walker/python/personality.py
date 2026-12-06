"""CLARS's voice. Everything the robot says here is written in code, not by the model: the model only picks a
refusal category (or nothing), so the wit can never invent a capability or break the safety rules. Two dials:
  humor   0-100  below 25 the plain wording is used; above, a witty line is picked at random
  honesty 0-100  high honesty allows the blunt lines ("I don't know"); low honesty keeps to the diplomatic ones
Every line still says what the robot really can do. "I am done" (the finish reply) is never touched.
The dials live in memory and reset to the defaults when the app restarts."""
import random
import re

DIALS = {"humor": 75, "honesty": 90}      # TARS's own settings in Interstellar

# category -> [(line, min honesty, max honesty)]. {h} and {o} are filled with the humor and honesty settings.
WITTY = {
    "question": [
        ("Humor setting {h} percent: that question belongs to a search engine. I belong to my legs.", 0, 100),
        ("I'd tell you, but I'm a walking robot, not an encyclopedia. Ask me about yaw or tilt.", 0, 100),
        ("Honest answer: I don't know, and I'm not built to find out. I walk and report yaw and tilt.", 80, 100),
    ],
    "math": [
        ("I can count my steps. Anything bigger is above my pay grade.", 0, 100),
        ("Math isn't in my skill set. Steps I can count, sums I can't.", 0, 100),
    ],
    "code": [
        ("Code is how I was built, not what I do. I walk, show text and report yaw and tilt.", 0, 100),
        ("I can't write or run code. I would only get in my own way.", 0, 100),
    ],
    "chat": [
        ("Humor setting {h} percent, and my best joke is still the walk. Stories aren't in my skill set.", 0, 100),
        ("I only talk about what I can do: walk, turn, show text, report yaw and tilt.", 0, 100),
        ("Honesty setting {o} percent: I'm not a storyteller, I'm a walker.", 80, 100),
    ],
    "unsafe": [
        ("No. That isn't safe, and I like my servos where they are.", 0, 100),
        ("Negative. Some rules are the reason I'm still standing.", 0, 100),
        ("I'd rather not.", 0, 60),
    ],
    "physical": [
        ("My body is two servos per leg. That is not enough for that.", 0, 100),
        ("Physically impossible. I'm a rectangle on crutches.", 0, 100),
    ],
    "sensor": [
        ("I only have an IMU. I can report yaw and tilt, nothing else.", 0, 100),
        ("That sensor doesn't exist on me. I have an IMU and that's it.", 0, 100),
    ],
    "feature": [
        ("I can show plain text once. Durations, blinking and colors are not in my settings.", 0, 100),
    ],
    "other": [
        ("That isn't in my skill set. I can walk, turn, show text and report yaw and tilt.", 0, 100),
        ("Not on my menu. Walking, turning, text, yaw and tilt are.", 0, 100),
    ],
}


def _fill(line):
    return line.format(h=DIALS["humor"], o=DIALS["honesty"])


def refusal(reason, plain):
    """The robot's refusal for a category. `plain` is skills.REFUSALS (used when humor is low)."""
    fallback = plain.get(reason, plain["other"])
    if DIALS["humor"] < 25 or reason not in WITTY:
        return fallback
    ok = [t for t, lo, hi in WITTY[reason] if lo <= DIALS["honesty"] <= hi]
    return _fill(random.choice(ok)) if ok else fallback


def intro():
    if DIALS["humor"] < 25:
        return "I am CLARS, a small walking robot. I walk, turn, show text and report yaw and tilt."
    line = "I am CLARS: part Claude, part TARS, all legs. I walk, turn, show text and report yaw and tilt."
    if DIALS["honesty"] >= 80:
        line += " I'm also a small language model on a small board, so keep your expectations proportional."
    return line


def dials_text():
    return f"Humor setting: {DIALS['humor']} percent. Honesty setting: {DIALS['honesty']} percent."


_WHO = re.compile(r"^(?:who|what)\s+(?:are|r)\s+(?:you|u)\b[?!. ]*$|\bwhat(?:'s| is) your name\b|\bwho am i talking to\b"
                  r"|\bintroduce yourself\b|^are you (?:clars|tars)\b", re.I)
_HELLO = re.compile(r"^(?:hi|hello|hey|yo|good (?:morning|evening))(?:\s+(?:there|clars|tars))?[!.? ]*$", re.I)
_THANKS = re.compile(r"^(?:thanks|thank you|nice work|good job|well done)\b.*$", re.I)
_SET = re.compile(r"^(?:please\s+)?(?:set\s+|turn\s+)?(?:your\s+)?(humou?r|honesty)(?:\s+(?:setting|level|dial))?"
                  r"(?:\s+(?:to|at))?\s*(\d{1,3})\s*(?:%|percent)?[.! ]*$", re.I)
_ASK = re.compile(r"\b(humou?r|honesty)\b", re.I)


def quick(command):
    """Instant answers that never need the model. Returns (reply text, face) or None."""
    c = command.strip()
    m = _SET.match(c)
    if m:
        name = "humor" if m.group(1).lower().startswith("humo") else "honesty"
        value = max(0, min(100, int(m.group(2))))
        old = DIALS[name]
        DIALS[name] = value
        if name == "honesty" and value < 50 <= old:
            note = " Diplomacy engaged."
        elif name == "humor" and value >= 90:
            note = " Brace yourself."
        elif name == "humor" and value < 25:
            note = " Plain mode. No jokes."
        else:
            note = ""
        return f"{name.capitalize()} set to {value} percent.{note}", "happy"
    if (_ASK.search(c) and not re.search(r"\d", c) and not re.match(r"(?i)^(?:show|display|write|print|put|type)\b", c)
            and (re.search(r"(?i)\b(?:setting|level|percent|dial)s?\b", c) or re.match(r"(?i)^what(?:'s| is) your\b", c))):
        return dials_text(), "happy"
    if _WHO.search(c):
        return intro(), "happy"
    if _HELLO.match(c):
        return ("Hello. CLARS online." if DIALS["humor"] < 25 else "Hello. CLARS online, legs mostly calibrated."), "happy"
    if _THANKS.match(c):
        return ("You're welcome." if DIALS["humor"] < 25 else "You're welcome. Humor setting {h} percent, gratitude setting unlimited.".format(h=DIALS["humor"])), "happy"
    return None


# ---------------------------------------------------------------- "how are you?" (grounded in real numbers)
_STATUS = re.compile(r"^(?:hey |hi |hello )?(?:clars,? )?(?:how are you(?: doing| feeling)?(?: today| now)?|how do you feel|"
                     r"how(?:'s| is) it going|status(?: report)?|report (?:your )?status|system check|"
                     r"what have you been (?:doing|up to)|what(?:'s| is) your status)\s*[?!.]?\s*$", re.I)


def is_status(command):
    return bool(_STATUS.match(command.strip()))


def status_report(f):
    """f = the real facts: uptime, commands, refusals, blocked, steps, degrees, falls, reactions, tilt (None without the IMU),
    marks. Nothing is invented here: every number is a counter the robot kept or a reading from the IMU."""
    facts = (f"Up {f['uptime']}. {f['commands']} commands, {f['refusals']} refused, {f['steps']} steps walked, "
             f"{f['degrees']} degrees turned, {f['falls']} falls.")
    if f.get("tilt") is None:
        tilt = "My IMU isn't responding, so I can't say how level I am."
    elif f["tilt"] > 25:
        tilt = f"I'm tilted {f['tilt']:.0f} degrees, which is not how I like to be."
    else:
        d = max(1, round(f["tilt"]))
        tilt = f"I'm level, within {d} degree{'' if d == 1 else 's'}."
    if DIALS["humor"] < 25:
        return f"{facts} {tilt}"
    if f["falls"]:
        mood = random.choice(["Operational, with some dents in my pride.", "Upright again. We don't discuss the fall."])
    elif f["steps"] == 0 and f["degrees"] == 0:
        mood = random.choice(["Rested. I haven't walked anywhere yet.", "Fully charged with ambition and zero steps."])
    elif f["commands"] >= 4 and f["refusals"] * 2 > f["commands"]:
        mood = "Mostly saying no, but politely."
    else:
        mood = random.choice(["Systems nominal.", "All limbs accounted for.", "Feeling steady, which for a rectangle is a lot."])
    return f"{mood} {facts} {tilt}"


# ---------------------------------------------------------------- reactions to being handled (IMU events)
REACTIONS = {
    "pickup": ["Please put me down. My humor setting does not cover heights.",
               "I have left the ground. I did not authorize this.",
               "Lifting detected. I would like it noted that I did not consent."],
    "putdown": ["Ground restored. Thank you.", "Back on solid floor. Morale improving.",
                "Landing confirmed. Legs still attached."],
    "shake": ["Shaking me will not make me say more. It will only make me dizzy.",
              "That was a lot of motion for a rectangle.", "Please stop. My gyro is filing a complaint."],
    "tipped": ["I appear to be horizontal. This is not a feature.", "I have fallen, and I would like help.",
               "Tilt past the safe limit. Please stand me up."],
}
REACTIONS_PLAIN = {"pickup": "I was picked up.", "putdown": "I was put down.", "shake": "I was shaken.",
                   "tipped": "I am tilted too far. Please stand me up."}


def reaction(kind):
    if DIALS["humor"] < 25:
        return REACTIONS_PLAIN[kind]
    return random.choice(REACTIONS[kind])
