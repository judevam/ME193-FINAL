#!/usr/bin/env python3
"""Turn a saved Q-learning table into a video of the robot learning (for the movie).

    python tools/qreplay_video.py tools/qtables/qtable_fwd_20261206-132109.json
    python tools/qreplay_video.py tools/qtables/qtable_fwd_20261206-132109.json --out learning.mp4 --seconds-per-try 0.8
    python tools/qreplay_video.py FILE.json --frame 20 --png try20.png        just one picture

Needs: pip install matplotlib numpy opencv-python   (no ffmpeg needed).
The table after every try is rebuilt by running that try's (state, action, reward, next state) through the Q-learning update again,
so what you see is the real learning, not an animation of made-up numbers. 1280 x 720, same layout as the page at /replay.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

BG, PANEL, EDGE = "#07090c", "#12161b", "#2e3640"
AMBER, ICE, GREEN, PURPLE, DIM, TXT = "#ffb454", "#7fd6ff", "#6ee7a0", "#d99bff", "#6f7d8c", "#c9d3dd"


def rebuild(d):
    """The table after 0, 1, 2 ... tries: a list of (Q, visits, item, update)."""
    a, g = d["params"]["alpha"], d["params"]["gamma"]
    nS, nA = len(d["states"]), len(d["actions"])
    Q, V = np.zeros((nS, nA)), np.zeros((nS, nA), dtype=int)
    frames = [(Q.copy(), V.copy(), None, None)]
    for it in d["history"]:
        upd = None
        if it["action"] is not None:
            s, ac, r, s2 = it["state"], it["action"], it["reward"], it["next_state"]
            old = Q[s, ac]
            al, gg = it.get("alpha", a), it.get("gamma", g)          # newer saves record the settings used for each try
            Q[s, ac] = old + al * (r + gg * Q[s2].max() - old)
            V[s, ac] += 1
            upd = (s, ac, old, Q[s, ac])
        frames.append((Q.copy(), V.copy(), it, upd))
    return frames


def narrate(d, item, upd):
    if item is None:
        return "Before the first try every entry in the table is 0: the robot knows nothing yet."
    st, ac = d["states"], d["actions"]
    if item["outcome"] == "ok":
        res = f"It drifted {item['yaw_step']} deg per step and rocked {max(item['pitch'], item['roll'])} deg, score {item['score']}."
    else:
        res = f"It FELL OVER, so the run stopped and the score was {item['score']}."
    if item["action"] is None:
        return f"Start: it measured the gait it began with. {res}"
    how = "tried a random change to explore" if item["explored"] else "chose the action with the best value so far"
    return (f"Try {item['t']}: in the state '{st[item['state']]}' it {how}: {ac[item['action']]}. {res} Reward {item['reward']:+}, "
            f"so Q went {upd[2]:.2f} -> {upd[3]:.2f}. Now in '{st[item['next_state']]}'.")


def render(d, frames, i, size=(1280, 720)):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from textwrap import fill

    Q, V, item, upd = frames[i]
    hist = d["history"]
    cur = max(0, i - 1)
    fig = plt.figure(figsize=(size[0] / 100, size[1] / 100), dpi=100, facecolor=BG)
    fig.text(0.017, 0.945, "C.L.A.R.S.  teaches itself to walk " + ("backwards" if d.get("kind") == "back" else "forwards"),
             color="#e8eef5", fontsize=19, fontweight="bold", family="monospace")
    fig.text(0.017, 0.905, f"Q-learning replay  |  alpha {d['params']['alpha']}, gamma {d['params']['gamma']}", color=DIM, fontsize=9, family="monospace")
    fig.text(0.983, 0.945, f"try {sum(1 for h in hist[:i] if h['action'] is not None)} / {sum(1 for h in hist if h['action'] is not None)}",
             color=AMBER, fontsize=19, fontweight="bold", ha="right", family="monospace")

    # --- the Q table
    ax = fig.add_axes([0.17, 0.40, 0.46, 0.42], facecolor=PANEL)
    sc = max(5.0, float(np.abs(Q).max()))
    shown = np.where(V > 0, Q, np.nan)
    ax.imshow(shown, cmap="RdYlGn", vmin=-sc, vmax=sc, aspect="auto")
    ax.set_xticks(range(len(d["actions"])), d["actions"], color=DIM, fontsize=8, family="monospace")
    ax.xaxis.tick_top()
    ax.set_yticks(range(len(d["states"])), d["states"], color=TXT, fontsize=9, family="monospace")
    for s in range(Q.shape[0]):
        for a in range(Q.shape[1]):
            if V[s, a]:
                ax.text(a, s - 0.08, f"{Q[s, a]:.1f}", ha="center", va="center", color="#111", fontsize=10, family="monospace", fontweight="bold")
                ax.text(a, s + 0.27, f"n={V[s, a]}", ha="center", va="center", color="#222", fontsize=7, family="monospace")
    for s in range(Q.shape[0]):
        tried = np.where(V[s] > 0)[0]
        if len(tried):
            b = tried[np.argmax(Q[s, tried])]
            ax.add_patch(plt.Rectangle((b - .5, s - .5), 1, 1, fill=False, ec=AMBER, lw=2.2))
    if upd:
        ax.add_patch(plt.Rectangle((upd[1] - .5, upd[0] - .5), 1, 1, fill=False, ec=ICE, lw=3.2))
    ax.set_xticks(np.arange(-.5, Q.shape[1]), minor=True)
    ax.set_yticks(np.arange(-.5, Q.shape[0]), minor=True)
    ax.grid(which="minor", color=BG, lw=2)
    ax.tick_params(which="both", length=0)
    for sp in ax.spines.values():
        sp.set_color(EDGE)
    fig.text(0.17, 0.893, "Q TABLE   (amber = best action found for that situation, blue = the cell just updated)", color=AMBER, fontsize=8, family="monospace")

    # --- charts on the right
    def chart(rect, title, series, hline=None):
        a = fig.add_axes(rect, facecolor=PANEL)
        for label, color, data, dots in series:
            xs = np.arange(len(data))
            data = np.array([np.nan if v is None else v for v in data], dtype=float)
            a.plot(xs, data, color=color, lw=1.2, alpha=.2)
            if dots:
                a.plot(xs[:cur + 1], data[:cur + 1], ".", color=color, ms=5, label=label)
            else:
                a.plot(xs[:cur + 1], data[:cur + 1], color=color, lw=2, label=label)
        if hline is not None:
            a.axhline(hline, color="#ff5c5c", ls="--", lw=1)
        if i > 0:
            a.axvline(cur, color=AMBER, alpha=.6, lw=1.2)
        a.set_title(title, color=AMBER, fontsize=8, loc="left", family="monospace")
        a.tick_params(colors=DIM, labelsize=7)
        a.legend(loc="lower left", fontsize=7, facecolor=PANEL, edgecolor=EDGE, labelcolor=DIM, ncol=4, framealpha=.9)
        for sp in a.spines.values():
            sp.set_color(EDGE)
        a.grid(color="#1b2330", lw=.6)

    ok = [h["outcome"] == "ok" for h in hist]
    best, run = [], -1e9
    for h in hist:
        if h["outcome"] == "ok":
            run = max(run, h["score"])
        best.append(run if run > -1e8 else None)
    chart([0.69, 0.66, 0.29, 0.2], "SCORE", [("each try", AMBER, [h["score"] if o else None for h, o in zip(hist, ok)], True), ("best so far", GREEN, best, False)])
    chart([0.69, 0.385, 0.29, 0.2], "GAIT NUMBERS (deg)", [(k, c, [h["params"][f] for h in hist], False) for k, c, f in
                                                       (("reach", AMBER, "reach"), ("push", ICE, "push"), ("trimL", GREEN, "trim_l"), ("trimR", PURPLE, "trim_r"))])
    chart([0.69, 0.11, 0.29, 0.2], "DRIFT PER STEP AND PEAK TILT", [("yaw/step", ICE, [h["yaw_step"] if o else None for h, o in zip(hist, ok)], False),
                                                              ("tilt", AMBER, [max(h["pitch"], h["roll"]) if o else None for h, o in zip(hist, ok)], False)], hline=10)

    # --- the sentence, and what it has learned so far
    fig.text(0.017, 0.325, "THIS TRY", color=AMBER, fontsize=8, family="monospace")
    if item:
        p = item["params"]
        fig.text(0.017, 0.29, f"gait: reach {p['reach']}  push {p['push']}  trim L {p['trim_l']}  trim R {p['trim_r']}", color=ICE, fontsize=10, family="monospace")
    fig.text(0.017, 0.255, fill(narrate(d, item, upd), 78), color=TXT, fontsize=9.5, family="monospace", va="top")
    rules = []
    for s, name in enumerate(d["states"]):
        tried = np.where(V[s] > 0)[0]
        if len(tried):
            rules.append(f"{name} -> {d['actions'][tried[np.argmax(Q[s, tried])]]}")
    fig.text(0.017, 0.085, "LEARNED SO FAR", color=AMBER, fontsize=8, family="monospace")
    fig.text(0.017, 0.06, fill("   |   ".join(rules) or "nothing yet", 100), color="#e8eef5", fontsize=9, family="monospace", va="top")

    fig.canvas.draw()
    img = np.asarray(fig.canvas.buffer_rgba())[:, :, :3].copy()
    plt.close(fig)
    return img


def main():
    ap = argparse.ArgumentParser(description="Render a saved Q table as a learning video.")
    ap.add_argument("file")
    ap.add_argument("--out", default=None, help="output .mp4 (default: next to the table)")
    ap.add_argument("--fps", type=int, default=10)
    ap.add_argument("--seconds-per-try", type=float, default=0.9)
    ap.add_argument("--hold-end", type=float, default=4.0, help="seconds to hold the last picture")
    ap.add_argument("--frame", type=int, default=None, help="render only this try, as a PNG (see --png)")
    ap.add_argument("--png", default=None)
    a = ap.parse_args()

    d = json.loads(Path(a.file).read_text(encoding="utf-8"))
    frames = rebuild(d)
    diff = max(abs(frames[-1][0] - np.array(d["Q"])).max(), 0)
    print(f"{len(d['history'])} tries rebuilt; difference from the saved table: {diff:.3f}")
    if a.frame is not None:
        import cv2
        out = a.png or "q-replay-frame.png"
        cv2.imwrite(out, cv2.cvtColor(render(d, frames, min(a.frame, len(frames) - 1)), cv2.COLOR_RGB2BGR))
        print("saved", out)
        return
    import cv2
    out = a.out or str(Path(a.file).with_suffix(".mp4"))
    writer = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"mp4v"), a.fps, (1280, 720))
    if not writer.isOpened():
        sys.exit("could not open a video writer (is opencv-python installed with video support?)")
    for i in range(len(frames)):
        bgr = cv2.cvtColor(render(d, frames, i), cv2.COLOR_RGB2BGR)
        hold = int(a.fps * (a.hold_end if i == len(frames) - 1 else a.seconds_per_try)) or 1
        for _ in range(hold):
            writer.write(bgr)
        print(f"\r  try {i}/{len(frames) - 1}", end="", flush=True)
    writer.release()
    print(f"\nsaved {out}")


if __name__ == "__main__":
    main()
