"""Talks to the local llama-server. The model only ever returns text allowed by GRAMMAR.
Only the standard library is used, so llm/bakeoff.py can import this file too.

The model writes a very short format (fewer tokens = faster on this CPU):
    ok:text hi          show "hi" on the display
    ok:yaw              report yaw
    ok:tilt;text hi     several steps are separated by ;
    no:math             refuse, with a category
parse() turns that into the plan dict that skills.validate() checks.
"""
import json
import os
import re
import urllib.request

# The app runs in a container; HOST_IP is the board's address, set by App Lab.
HOST = os.environ.get("HOST_IP", "msgpack-rpc-router")
LLM_URL = os.environ.get("LLM_URL", f"http://{HOST}:8081/v1/chat/completions")

GRAMMAR = r'''
root ::= ok | no
ok ::= "ok:" step (";" step)*
no ::= "no:" reason
reason ::= "question" | "math" | "code" | "chat" | "unsafe" | "physical" | "sensor"
step ::= "text " str | "yaw" | "tilt" | "done"
str ::= [a-zA-Z0-9 .,!?']{1,30}
'''

SYSTEM = (
    "You control a small robot. Reply in one short line. You can ONLY do these things: "
    "'text <words>' shows short text on its LED display; "
    "'yaw' reports how far it has turned; 'tilt' reports how tilted it is; "
    "'done' only when the user asks you to report that you finished. "
    "Write ok: then the steps separated by ;  Example: ok:text hi;tilt. "
    "If the request is anything else, write no: and a reason category: "
    "question (facts, trivia, weather), math, code, chat (jokes, stories), unsafe, "
    "physical (things a robot cannot do), or sensor (measuring anything except yaw and tilt)."
)

SHOTS = [
    ("put hello on the display", "ok:text hello"),
    ("what is your yaw", "ok:yaw"),
    ("print the word cat on the led", "ok:text cat"),
    ("tell me a riddle", "no:chat"),
    ("how tilted are you", "ok:tilt"),
    ("show ok on the screen", "ok:text ok"),
    ("what is 5 plus 5", "no:math"),
    ("how hot is it in here", "no:sensor"),
    ("who invented the telephone", "no:question"),
    ("write the number 7 on the matrix", "ok:text 7"),
    ("report that you finished", "ok:done"),
]


def parse(line):
    """'ok:text hi;tilt' -> {'can_do': True, 'plan': [...]}. Raises ValueError on anything else."""
    line = line.strip()
    if line.startswith("no:"):
        return {"can_do": False, "plan": [{"skill": "unsupported", "reason": line[3:].strip()}]}
    if not line.startswith("ok:"):
        raise ValueError(f"unexpected model output {line!r}")
    plan = []
    for step in line[3:].split(";"):
        step = step.strip()
        if step.startswith("text "):
            plan.append({"skill": "led_text", "text": step[5:]})
        elif step == "yaw":
            plan.append({"skill": "report_yaw"})
        elif step == "tilt":
            plan.append({"skill": "report_tilt"})
        elif step == "done":
            plan.append({"skill": "say_done"})
        else:
            raise ValueError(f"unknown step {step!r}")
    return {"can_do": True, "plan": plan}


def plan_with_llm(command):
    """Ask the model. Returns the plan dict. Raises on network or parse failure."""
    messages = [{"role": "system", "content": SYSTEM}]
    for user, assistant in SHOTS:
        messages.append({"role": "user", "content": user})
        messages.append({"role": "assistant", "content": assistant})
    messages.append({"role": "user", "content": command})
    body = json.dumps({
        "messages": messages,
        "grammar": GRAMMAR,
        "max_tokens": 60,
        "temperature": 0,
    }).encode()
    req = urllib.request.Request(LLM_URL, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.load(resp)
    return parse(data["choices"][0]["message"]["content"])


_SHOW = re.compile(r"^\s*(?:please\s+)?(?:show|display|write|type|print|put)\s+(.+?)(?:\s+on\s+(?:the\s+)?\w+(?:\s+\w+)?)?\s*$", re.I)


def plan_with_rules(command):
    """No-LLM fallback (for debugging the plumbing with USE_LLM=0)."""
    low = command.lower()
    if "yaw" in low:
        return {"can_do": True, "plan": [{"skill": "report_yaw"}]}
    if "tilt" in low:
        return {"can_do": True, "plan": [{"skill": "report_tilt"}]}
    m = _SHOW.match(command)
    if m:
        return {"can_do": True, "plan": [{"skill": "led_text", "text": m.group(1)}]}
    return {"can_do": False, "plan": [{"skill": "unsupported", "reason": "other"}]}
