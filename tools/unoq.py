#!/usr/bin/env python3
"""Control the CLARS board over SSH (replaces the adb commands). Works the same in PowerShell and Git Bash.

    python tools/unoq.py deploy        stop the app, copy the code over, start it again, then follow the log (Ctrl+C leaves it running)
    python tools/unoq.py push          copy app/me193-walker to the board (no restart)
    python tools/unoq.py start | stop | restart
    python tools/unoq.py status        is the app running? the board's address, Wi-Fi, model server
    python tools/unoq.py logs          the last 100 log lines (add -f to follow)
    python tools/unoq.py shell         an interactive shell on the board
    python tools/unoq.py shutdown      stop the app, then shut the board down safely (asks for the board's password)

It uses the SSH host name "unoq" from ~/.ssh/config (HostName = the board's address). Another name: set UNOQ_HOST.
Needs the OpenSSH client and tar, both of which come with Windows 10/11 and Git Bash.
"""
import os
import subprocess
import sys
from pathlib import Path

HOST = os.environ.get("UNOQ_HOST", "unoq")
APP_ID = "user:me193-walker"
REMOTE_DIR = "/home/arduino/ArduinoApps/me193-walker"
LOCAL_DIR = Path(__file__).resolve().parent.parent / "app" / "me193-walker"
SSH = ["ssh", "-o", "ConnectTimeout=8"]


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
        pass
