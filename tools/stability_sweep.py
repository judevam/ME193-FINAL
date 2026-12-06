#!/usr/bin/env python3
"""Find the biggest push-back that keeps the walker stable, measured with the IMU.

    python tools/stability_sweep.py                       forward, pushes 2 4 6 8 10 12, 2 steps each
    python tools/stability_sweep.py --kind back --pushes 2 4 6
    python tools/stability_sweep.py --limit 8 --save      stricter, and write the answer into tuning.json
    python tools/stability_sweep.py --simulate            try the tool with a made-up robot

Why: at the end of each step the legs lift while they are still pushed back behind the body. A big push-back lets the
body pitch forward as it lowers (the robot tips onto its face). This tries the SMALLEST push first, walks 2 steps,
and reads the biggest pitch/roll the IMU saw. It stops at the first push that rocks more than --limit degrees (or
falls), so it never goes further into the unstable range than one try. Then it picks the biggest push that was OK.

Needs: the IMU wired and 'imu level' done, the robot on the floor with about a metre of clear space in front of it
and behind it, your hand near the servo battery. Ctrl+C stops it and turns the servos off.
Nothing is written to tuning.json unless you pass --save.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import self_tune as st  # noqa: E402  (reuses the robot connection, the simulator and the tuning.json helpers)


def main():
    ap = argparse.ArgumentParser(description="Find the biggest stable push-back.")
    ap.add_argument("--kind", choices=st.KINDS, default="fwd")
    ap.add_argument("--pushes", type=int, nargs="+", default=[2, 4, 6, 8, 10, 12])
    ap.add_argument("--steps", type=int, default=2, help="steps per try, 1-5 (default 2)")
    ap.add_argument("--limit", type=float, default=10.0, help="most rocking (degrees of pitch or roll) that counts as stable")
    ap.add_argument("--save", action="store_true", help="write the chosen push into tuning.json")
    ap.add_argument("--simulate", action="store_true", help="use a made-up robot (no hardware)")
    a = ap.parse_args()
    a.steps = max(1, min(5, a.steps))
    pushes = sorted(set(max(0, min(20, p)) for p in a.pushes))

    robot = st.Sim() if a.simulate else st.Robot()
    robot.check()
    start = st.load_start()[a.kind]
    print(f"Starting numbers for '{a.kind}': {st.fmt(start)}   (the sweep changes only the push)\n")
    if not a.simulate and input("Robot on the floor with clear space, hand near the battery. Type go to start: ").strip().lower() != "go":
        return

    results = []
    try:
        print("  push   pitch   roll   yaw/step   outcome")
        for push in pushes:
            p = dict(start, push=push)
            robot.set_gait(a.kind, p)
            res = robot.trial(a.kind, a.steps)
            tilt = max(res["pitch"], res["roll"])
            print(f"  {push:4d}  {res['pitch']:6.1f}  {res['roll']:5.1f}  {res['yaw'] / a.steps:8.1f}   {res['outcome']}")
            results.append((push, tilt, res["outcome"]))
            if res["outcome"] != "ok":
                print("\n  It fell or tipped past the guard: stopping. Stand it up before doing anything else.")
                break
            robot.move(st.OPPOSITE[a.kind], a.steps)          # walk back to where it started
            if tilt > a.limit:
                print(f"\n  More than {a.limit:.0f} degrees of rocking: stopping here. Larger pushes would be worse.")
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopped by you.")
    finally:
        robot.stop()
        robot.off()

    good = [push for push, tilt, outcome in results if outcome == "ok" and tilt <= a.limit]
    if not good:
        print(f"\nNo push was stable (under {a.limit:.0f} degrees). Try smaller values, e.g. --pushes 0 1 2 3, and check the "
              "battery and electronics are mounted low and near the middle of the body.")
        return
    best = max(good)
    print(f"\nBiggest stable push: {best}   (rocking stayed under {a.limit:.0f} degrees)")
    chosen = dict(start, push=best)
    if a.simulate:
        return
    if a.save:
        st.save_tuning({a.kind: chosen})
    else:
        print("Not saved. Run again with --save, or enter it on the calibration page.")
    print(f"To use it now without restarting:  python tools/mqtt_test.py \"gait set {a.kind} {chosen['reach']} {best} {chosen['trim_l']} {chosen['trim_r']}\"")


if __name__ == "__main__":
    main()
