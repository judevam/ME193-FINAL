#!/usr/bin/env python3
"""Control the CLARS board over SSH (replaces the adb commands). Works the same in PowerShell and Git Bash.

    python tools/unoq.py deploy        stop the app, copy the code over, start it again, then follow the log (Ctrl+C leaves it running)
    python tools/unoq.py push          copy app/me193-walker to the board (no restart)
    python tools/unoq.py start | stop | restart
    python tools/unoq.py status        is the app running? the board's address, Wi-Fi, model server
    python tools/unoq.py logs          the last 100 log lines (add -f to follow)
    python tools/unoq.py shell         an interactive shell on the board
    python tools/unoq.py shutdown      stop the app, then shut the board down safely (asks for the board's password)
    python tools/unoq.py memory        memory, disk, CPU load and what each container uses
    python tools/unoq.py persona start [model.gguf]|stop|status      the second, small "personality" model server (port 8082)

It tries the SSH host names "unoq" (Tufts_Robot) then "unoq-alt" (other Wi-Fi) from ~/.ssh/config and uses the first that answers.
To force one, set UNOQ_HOST (e.g. UNOQ_HOST=unoq-alt).
Needs the OpenSSH client and tar, both of which come with Windows 10/11 and Git Bash.
"""
import os
import subprocess
import sys
from pathlib import Path

HOSTS = ["unoq", "unoq-alt"]
HOST = os.environ.get("UNOQ_HOST", "")
APP_ID = "user:me193-walker"
REMOTE_DIR = "/home/arduino/ArduinoApps/me193-walker"
LOCAL_DIR = Path(__file__).resolve().parent.parent / "app" / "me193-walker"
SSH = ["ssh", "-o", "ConnectTimeout=8"]
PERSONA_SCRIPT = Path(__file__).resolve().parent / "start-persona.sh"


def probe(name):
    """Can we ssh to this host? Returns (answers, why-not). A hard timeout covers every stage, not just the TCP connect."""
    try:
        r = subprocess.run(["ssh", "-o", "ConnectTimeout=4", "-o", "BatchMode=yes", "-o", "ConnectionAttempts=1", name, "true"],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        return False, "timed out after 10 s"
    except OSError as exc:
        return False, str(exc)
    if r.returncode == 0:
        return True, ""
    lines = (r.stderr or "").strip().splitlines()
    return False, (lines[-1] if lines else f"ssh exit {r.returncode}")


def pick_host():
    """Use UNOQ_HOST if set. Otherwise probe every host in HOSTS at the same time and use the first (in order) that answers."""
    global HOST
    if HOST:
        return
    from concurrent.futures import ThreadPoolExecutor
    print("[looking for the board: " + ", ".join(HOSTS) + " ...]", flush=True)
    with ThreadPoolExecutor(len(HOSTS)) as pool:
        results = list(pool.map(probe, HOSTS))
    for name, (ok, why) in zip(HOSTS, results):
        print(f"[{name}: {'answers' if ok else 'no answer (' + why + ')'}]", flush=True)
    for name, (ok, _) in zip(HOSTS, results):
        if ok:
            HOST = name
            return
    sys.exit("No board found on any of: " + ", ".join(HOSTS) + ".\n"
             "Is it powered, booted (the LED matrix animation has stopped) and on the same Wi-Fi as this laptop?\n"
             "With USB plugged in: adb shell ip -4 -o addr show wlan0   then update HostName in ~/.ssh/config.")


def ssh(command, tty=False, check=True):
    cmd = SSH + (["-t"] if tty else []) + [HOST, command]
    result = subprocess.run(cmd)
    if check and result.returncode:
        sys.exit(f"ssh failed (exit {result.returncode}). Is the board on and on the same network? Try: python tools/unoq.py status")
    return result.returncode


def app(verb):
    return ssh(f"arduino-app-cli app {verb} {APP_ID}", check=False)


def push():
    """Copy the app folder with tar over ssh (no rsync needed). Files deleted locally are not deleted on the board."""
    if not LOCAL_DIR.exists():
        sys.exit(f"Not found: {LOCAL_DIR}")
    tar = subprocess.Popen(["tar", "-cf", "-", "--exclude=__pycache__", "--exclude=*.pyc", "-C", str(LOCAL_DIR), "."],
                           stdout=subprocess.PIPE)
    remote = subprocess.run(SSH + [HOST, f"mkdir -p {REMOTE_DIR} && tar -xf - -C {REMOTE_DIR}"], stdin=tar.stdout)
    tar.stdout.close()
    if tar.wait() or remote.returncode:
        sys.exit("push failed")
    print(f"Copied {LOCAL_DIR.name} to {HOST}:{REMOTE_DIR}")


def status():
    ssh("echo \"board: $(hostname) $(uptime -p)\"; ip -4 -o addr show wlan0 | awk '{print \"wifi address: \" $4}'; "
        "nmcli -t -f NAME,DEVICE con show --active | grep wlan0 | sed 's/^/wifi network: /'; "
        "echo '--- app'; arduino-app-cli app ps; "
        "echo '--- model server'; curl -s -m 3 localhost:8081/health || echo 'not answering'; echo")


def main():
    args = sys.argv[1:]
    verb = args[0] if args else ""
    if verb:
        pick_host()
    if verb == "push":
        push()
    elif verb == "stop":
        app("stop")
    elif verb == "start":
        app("start")
    elif verb == "restart":
        app("stop")
        app("start")
    elif verb == "deploy":
        app("stop")
        push()
        app("start")
        print("\nFollowing the log. The first start after a sketch change compiles for a few minutes. Ctrl+C leaves the app running.\n")
        try:
            ssh(f"arduino-app-cli app logs {APP_ID} --follow", check=False)
        except KeyboardInterrupt:
            pass
    elif verb == "logs":
        ssh(f"arduino-app-cli app logs {APP_ID} " + ("--follow" if "-f" in args else "--tail 100"), check=False)
    elif verb == "status":
        status()
    elif verb == "shell":
        subprocess.run(SSH + [HOST])
    elif verb == "memory":
        ssh("free -m; echo; df -h / | tail -2; echo; echo \"cores: $(nproc)   load: $(cat /proc/loadavg)\"; echo; "
            "docker stats --no-stream --format '{{.Name}}: memory {{.MemUsage}}, cpu {{.CPUPerc}}' 2>&1", check=False)
    elif verb == "persona":
        sub = args[1] if len(args) > 1 else "status"
        if sub == "start":
            print("Starting the personality server on the board (the first start loads the model: give it about a minute)...")
            model = args[2] if len(args) > 2 and all(c.isalnum() or c in "-_." for c in args[2]) else ""     # e.g. Llama-3.2-1B-Instruct-Q4_K_M.gguf
            with open(PERSONA_SCRIPT, "rb") as script:
                subprocess.run(SSH + [HOST, "sh -s -- " + model], stdin=script)
        elif sub == "stop":
            ssh("docker rm -f persona", check=False)
        else:
            ssh("docker ps --filter name=persona --format '{{.Names}}: {{.Status}}'; curl -s -m 3 localhost:8082/health || echo 'persona server not answering'; echo", check=False)
    elif verb == "shutdown":
        app("stop")
        print("\nShutting the board down. Type the board's password when asked (nothing shows as you type).\n"
              "Do NOT run 'docker stop llm'. Wait about 30 seconds, then unplug the power.")
        ssh("sudo shutdown -h now", tty=True, check=False)
    else:
        print(__doc__)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[interrupted]")
