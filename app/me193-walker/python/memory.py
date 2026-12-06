"""CLARS's memory: what it just did (so "again" and "undo" work), headings it was asked to remember, and the
counters behind "how are you?". Plain Python with no robot code in it. Only things that really happened are recorded:
a movement counts once it has finished, and nothing is remembered after a fall or a stop, so "undo" can never
replay a move that did not complete."""
import collections
import time

INVERSE_KIND = {"walk": "back", "back": "walk", "left": "right", "right": "left"}


def inverse(step):
    """The step that cancels `step` (a (skill, args) pair), or None if it cannot be undone."""
    skill, args = step
    if skill in INVERSE_KIND:
        return (INVERSE_KIND[skill], {"steps": args["steps"], "asked": args["steps"]})
    if skill == "turn":
        return ("turn", {"dir": "right" if args["dir"] == "left" else "left", "deg": args["deg"]})
    return None


class Memory:
    def __init__(self):
        self.started = time.time()
        self.marks = {}                 # name -> yaw (degrees, gyro) when it was marked
        self.last_motion = []           # (skill, args) steps that finished in the most recent plan that moved
        self.current = []
        self.recent = collections.deque(maxlen=8)    # (command, outcome)
        self.stats = {"commands": 0, "refusals": 0, "blocked": 0, "falls": 0, "stops": 0, "steps": 0,
                      "degrees": 0, "reactions": 0}
        self.last_fall = None

    # -- planning helpers (used while a plan is being checked)
    def repeat_plan(self, times):
        return [(s, dict(a)) for _ in range(max(1, min(3, times))) for s, a in self.last_motion]

    def undo_plan(self):
        return [inv for inv in (inverse(step) for step in reversed(self.last_motion)) if inv]

    # -- recording what actually happened
    def begin_plan(self):
        self.current = []

    def add_motion(self, step):
        skill, args = step
        self.current.append((skill, dict(args)))
        if skill == "turn":
            self.stats["degrees"] += args["deg"]
        else:
            self.stats["steps"] += args["steps"]

    def end_plan(self, outcome):
        if outcome == "ok" and self.current:
            self.last_motion = self.current
        elif outcome in ("fell", "stopped", "timeout", "stalled", "busy", "nodriver"):
            self.last_motion = []       # do not replay or undo something that did not finish cleanly
            if outcome == "fell":
                self.stats["falls"] += 1
                self.last_fall = time.time()
            elif outcome == "stopped":
                self.stats["stops"] += 1
        self.current = []

    def uptime_text(self):
        s = int(time.time() - self.started)
        if s < 90:
            return f"{s} seconds"
        if s < 5400:
            return f"{s // 60} minutes"
        return f"{s / 3600:.1f} hours"
