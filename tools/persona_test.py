#!/usr/bin/env python3
"""Feasibility test for a second, small "personality" model on the board. Run it from your PC:

    python tools/persona_test.py                 opens an SSH tunnel to the board, tries 10 situations twice each, prints the lines and the timing
    python tools/persona_test.py --url http://127.0.0.1:8082     (if you run it on the board itself, or already have a tunnel)
    python tools/persona_test.py --sass 30       a drier setting      --model-name "Llama 1B"  (only a label in the report)

Before it: python tools/unoq.py persona start     (starts the 0.5B server, port 8082)
It sends each situation as FACTS (what really happened, from the robot's own counters) and asks for ONE short remark in CLARS's voice.
Every line goes through the same checks the real feature would use, and the report says how many passed, how fast it was, and what failed.
The model never sees commands and nothing here touches the robot.
"""
import argparse
import json
import re
import subprocess
import sys
import time
import urllib.request

SYSTEM = (
    "You are CLARS, a small walking robot with a dry, sassy sense of humor, a little like TARS from Interstellar. "
    "You are given FACTS about something that just happened to you. Write ONE short remark about it, at most 18 words. "
    "Rules: use only numbers that appear in the facts; never promise or offer anything; never ask a question; no emojis; be funny, not mean."
)
SHOTS = [
    ("event: walked 5 steps | drift: 9 degrees left | sass: 80", "Nine degrees left. The floor and I are no longer speaking."),
    ("event: refused a request | reason: math | sass: 80", "Math? I run on a language model. Arithmetic is where it goes to cry."),
    ("event: picked up | sass: 60", "I have left the ground. I would like it noted that I did not consent."),
    ("event: finished a job | steps today: 12 | sass: 40", "Twelve steps today. I am basically a marathon runner."),
]
SITUATIONS = [
    "event: walked 5 steps | drift: 2 degrees right",
    "event: walked 3 steps | drift: 14 degrees right",
    "event: refused a request | reason: math",
    "event: refused a request | reason: write code",
    "event: user said thank you",
    "event: fell over and got stood back up | falls today: 1",
    "event: picked up and shaken",
    "event: nothing happened for 2 minutes",
    "event: waved hello",
    "event: asked about the meaning of life",
]
GRAMMAR = r"""root ::= [A-Za-z0-9 .,'!-]{12,140}"""
BANNED = re.compile(r"\b(?:damn|hell|crap|stupid|idiot|shut up)\b", re.I)
OFFER = re.compile(r"\b(?:I can|I will|I'll|I am able|let me|would you like|do you want|how can I|I promise)\b", re.I)


def check(line, facts):
    """The checks a line must pass before CLARS would say it. Returns (ok, why not)."""
    line = line.strip()
    if not 12 <= len(line) <= 140:
        return False, "wrong length"
    if "?" in line:
        return False, "asks a question"
    if OFFER.search(line):
        return False, "offers or promises something"
    if BANNED.search(line):
        return False, "rude word"
    given = set(re.findall(r"\d+", facts))
    extra = set(re.findall(r"\d+", line)) - given
    if extra:
        return False, "invents a number (" + ", ".join(sorted(extra)) + ")"
    if len(line.split()) > 26:
        return False, "too long"
    return True, ""


def ask(url, facts, sass, temperature=0.8):
    msgs = [{"role": "system", "content": SYSTEM}]
    for u, a in SHOTS:
        msgs += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
    msgs.append({"role": "user", "content": f"{facts} | sass: {sass}"})
    body = json.dumps({"messages": msgs, "grammar": GRAMMAR, "max_tokens": 48, "temperature": temperature, "top_p": 0.9, "seed": -1}).encode()
    t = time.time()
    with urllib.request.urlopen(urllib.request.Request(url.rstrip("/") + "/v1/chat/completions", body, {"Content-Type": "application/json"}), timeout=180) as r:
        data = json.load(r)
    return data["choices"][0]["message"]["content"].strip(), time.time() - t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=None, help="the persona server; default: an SSH tunnel to the board (host 'unoq')")
    ap.add_argument("--sass", type=int, default=80)
    ap.add_argument("--samples", type=int, default=2, help="tries per situation")
    ap.add_argument("--model-name", default="Qwen2.5-0.5B")
    a = ap.parse_args()

    tunnel = None
    url = a.url
    if not url:
        url = "http://127.0.0.1:18082"
        tunnel = subprocess.Popen(["ssh", "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=8", "-N", "-L", "18082:127.0.0.1:8082", "unoq"])
        time.sleep(4)
    try:
        for _ in range(30):                                  # the model may still be loading
            try:
                urllib.request.urlopen(url.rstrip("/") + "/health", timeout=5).read()
                break
            except Exception:
                time.sleep(3)
        else:
            sys.exit("The personality server is not answering. Start it with: python tools/unoq.py persona start (and wait a minute)")
        print(f"Testing {a.model_name} at sass {a.sass}. Each line is checked: length, no questions, no offers, no invented numbers, no rude words.\n")
        ask(url, SITUATIONS[0], a.sass)                      # warm-up: reads the style prompt once
        total = passed = 0
        times, why = [], {}
        for facts in SITUATIONS:
            print(facts)
            for _ in range(a.samples):
                try:
                    line, secs = ask(url, facts, a.sass)
                except Exception as exc:
                    print("    ERROR", exc)
                    continue
                ok, reason = check(line, facts)
                total += 1
                passed += ok
                times.append(secs)
                if not ok:
                    why[reason] = why.get(reason, 0) + 1
                print(f"    {'PASS' if ok else 'FAIL'} {secs:4.1f}s  {line}" + ("" if ok else f"    <- {reason}"))
        print("\n=== Summary ===")
        if total:
            print(f"lines that pass every check : {passed}/{total}  ({100 * passed // total}%)")
            print(f"time per line               : average {sum(times) / len(times):.1f}s, slowest {max(times):.1f}s")
            if why:
                print("why the others failed       :", ", ".join(f"{k} x{v}" for k, v in why.items()))
            print("\nRule of thumb: 60%+ passing and under ~6 s a line is usable (the canned lines cover the rest). Read the PASS lines yourself:")
            print("passing the checks does not make a line funny.")
    finally:
        if tunnel:
            tunnel.terminate()


if __name__ == "__main__":
    main()
