# ME193 Final: an on-device LLM that drives a TARS-style walker

**Due: Monday 2026-12-08.** Solo. Plan written 2026-11-29 (9 days).

## The assignment (short)
Put a small LLM on the Arduino UNO Q. It must:
- take commands from MQTT (`test.mosquitto.org`, topic `ME193/q/jude/cmd`), run them through the LLM, do what is asked;
- reply on `ME193/q/jude` ("I am done", or requested info such as yaw) and publish what it is doing on `ME193/q/jude/status`;
- be wrapped in a totally cool application.

Write-up: compare 2+ models and say why we chose one; a 1-min stop-action movie of how the system
works (no voice-over); a 2-4 min stop-action movie of how the transformer works (with my voice-over);
limitations and successes; what I'd do next; intro paragraph, GitHub link, reflection questions,
everything needed to replicate it (CAD etc.).

Rubric: works (top tiers: highly repeatable; knows its limits and returns no garbage outside its
domain), creative, looks great (Notion page that tells the story).

## Constraints, stated up front (Kat's advice)
- **On-device and offline.** No cloud LLM API. Only MQTT needs a network.
- **Hardware:** Arduino UNO Q, 4 GB RAM shared with Linux, web page. No camera (decided 2026-11-30). CPU is 4x Cortex-A53, no useful GPU.
  So the model budget is about 1B parameters at 4-bit.
- **Safety:** the LLM never runs free-form code. It only chooses from a whitelist of skills with range-checked
  arguments. Motion limits live outside the model. `stop` always works.
- **Method:** ask for reasoning and measurements, not just code. Build in stages (below).

## The concept: a companion with a real mind
A TARS-style walker (rectangular body, pivoting legs). The creativity is in how its mind works:
1. **Personality dials that are real model knobs.** Humor / honesty / caution percentages. Humor sets
   sampling temperature and the system prompt, caution sets motor speed and range limits, honesty sets
   whether it refuses or guesses. Same command, visibly different behavior. Doubles as the explanation of
   softmax and temperature in the transformer movie.
2. **Honest sensors.** Every number (yaw, tilt, steps) comes from a skill, never from the model's
   text. Evidence: a side-by-side test of a plain LLM making up a yaw value vs. this robot reading the IMU or
   saying "I can't measure that".
3. **Teachable tricks.** "When someone gets close, back up and look worried. Call it spooked." The LLM compiles
   that into a saved macro that runs without the model afterward and can be called by name.
4. **Emotion through motion.** BB-8-style moods: the model outputs a mood, fixed motion and LED-matrix patterns play.
Later ideas if there is time: named places (dead reckoning + AprilTags).
5. **A voice (sidelined 2026-11-30, stretch only).** Findings: the UNO Q's Linux audio is analog only (headphone / line-out
   / earpiece; no external I2S), so the NS4168 I2S amp kit will not connect to it directly. Options: a USB audio
   adapter or USB speaker (via a powered USB-C hub), or an analog amp (PAM8403/PAM8302) if the board's audio pins are
   reachable. Speech: espeak-ng (offline), speaking only the code-written reply sentences, never raw model text.

## Architecture
```
MQTT cmd -> LLM (grammar-constrained JSON) -> validator + safety layer -> skills -> MQTT reply + /status
              ^ dials: humor -> temperature/prompt, caution -> speed limits, honesty -> refuse vs guess
```
- JSON grammar (llama.cpp GBNF) forces valid output, e.g. `{"plan":[{"skill":"led_text","text":"Hi"},{"skill":"say_done"}]}`.
- Explicit `unsupported` skill: "I can't do that, but I can do X".
- Skills: LED text/animations, IMU (yaw, tilt, accel), steps/heading (from Campus Nav), servo moves (walk, turn, look), status, done.
- Safety: whitelist, argument clamping, keyword `stop` handled before the LLM, watchdog on motion, servos off
  if the IMU reports a fall.

## Walker mechanism (decided 2026-11-30)
Four micro servos, a two-frame "crutch" gait: inner body (electronics, skids) + two outer legs.
- **2 lift servos** inside the inner body, one per leg, each pushing its outer leg up/down (pushrod to a per-leg
  parallelogram guide or a vertical slide). Planted weight goes through printed stop blocks, not the servos.
- **2 swing servos**, one on each outer leg, swinging it fore/aft.
- **Gait A (start here):** both legs together: raise -> reach forward -> plant (body rises 3-5 mm) -> push back.
  The skids carry the robot whenever the legs are up, so no balance problem.
- **Gait B (stretch):** alternating legs. Needs an IMU roll guard.
- **Turning:** unequal swing, or opposite swing to pivot in place.
- **Power:** separate 5 V supply, >= 3 A, common ground with the Q, 470 uF cap on the rail, stagger servo moves.
- Prototype in cardboard/popsicle sticks first to find lift travel and foot friction before printing.
- Keyframe gait table and servo sketch come after CAD.

## Stretch goal (later, not now): learn to get up after a fall
Idea: use RL, a small neural net, or some other ML to teach the robot to recover after it is knocked down.
Not planned for the Dec 8 deadline; only if the must-haves are finished and there is time left. Notes for when it comes up:
- The IMU already detects a fall (tilt over 45 deg turns the servos off), so the trigger exists.
- Four servos (2 lift, 2 swing) is a small action space; the IMU gives the state (pitch, roll, yaw rate).
- Likely approach: train in simulation (or a simple physics model) and transfer, or use a small search/evolution over
  scripted get-up sequences, rather than learning on the real robot where falls are slow and can break parts.
- Safety rules would stay outside the learned policy: servo angle limits, current/time limits, and `stop`.
- Whether the body can physically right itself at all (leg reach, torque) has to be settled in the CAD first.

## Two tracks, in parallel
- **Track 1: CAD/hardware (Nov 30 on).** All CAD first (body, leg linkages, stops, feet, servo mounts), print as parts
  finish. This blocks nothing in Track 2 until Stage 3.
- **Track 2: software (starts now).** Highest priority is the LLM running on the UNO Q (Stage 1). Stages 0-2 need no
  body at all: test with the LED matrix, IMU and MQTT. Servo skills plug in at Stage 3.

## Status (2026-11-30)
- Done: llama.cpp runs on the board (Arduino's `llamacpp-runner` image, started by `tools/start-llm.sh`);
  Qwen2.5-1.5B chosen for now (21/22 on `llm/bakeoff.py`, 3.4 s per command); MQTT app in `app/me193-walker/`
  (command -> LLM -> validator -> skills -> reply + status; `stop` handled before the model); LED text skill;
  yaw/tilt skills with honest "IMU not responding" fallback; `tools/mqtt_test.py` test client.
- Done (2026-11-30, later): IMU wired and reporting real yaw/tilt; model comparison finished (Qwen2.5-1.5B chosen,
  see `llm/RESULTS.md`); gait software written and tested with the servos unplugged: `walk N`, `back N`, `left N`,
  `right N` skills (model -> validator clamps to 5 steps per command, 8 per plan -> sketch gait state machine),
  `stop` returns the legs to rest in ~0.3 s, tilt over 45 deg while moving turns the servos off, 30 s watchdog on the MCU.
  Model routes the new commands correctly (29/30 on `llm/bakeoff.py`).
- Not yet: reboot test of the LLM auto-start, true model RAM footprint, CAD, and tuning the gait on the real robot.

### Gait calibration checklist (when the body is built)
All constants are at the top of `app/me193-walker/sketch/sketch.ino`. Default pins: lift L=D3, lift R=D5, swing L=D6, swing R=D9.
1. Power the servos from a separate 5 V supply, grounds shared. Keep the legs off the ground for the first run.
2. Send `walk forward 1 steps`. If a lift servo moves the wrong way, swap its `LIFT_UP`/`LIFT_DOWN` values.
3. Set `LIFT_UP` / `LIFT_DOWN` so the planted legs raise the body about 3-5 mm.
4. If a leg swings the wrong way for "forward", flip its `SWING_SIGN`. Then tune `SWING_AMP`.
5. Try `left 2` and `right 2`; if it turns the wrong way, swap the left and right turn directions in `gait_start`.
6. Raise `GAIT_SPEED` in `skills.py` only after the motion is reliable at speed 2.

## Schedule (Nov 29 - Dec 8)
| Dates | Stage | Done when |
|---|---|---|
| Nov 29-30 | **0. No model.** Repo, MQTT command handler, "Hi" on the matrix, "I am done" reply, `/status`. Start CAD for the body (printing takes long, do it in parallel). | The example command works every time |
| Dec 1-2 | **1. Model bake-off.** Measure board RAM, get llama.cpp running, test 3 models. | Table of tokens/s, RAM, latency, accuracy on a 50-command set (incl. out-of-domain) |
| Dec 2-3 | **2. Grammar + skills v1.** JSON grammar, validator, LED, IMU, status, done, refuse. | In-domain and out-of-domain tests pass |
| Dec 3-5 | **3. Body.** Print, servos, walk and turn gait, safety limits. | It walks and stops safely |
| Dec 5-6 | **4. Twists.** Honest-sensor test and dials first, then teachable tricks, then emotion motions. | Each demoable in a clip |
| Dec 5-7 | **5. Movies + write-up.** 1-min system movie, 2-4 min transformer movie with voice-over, Notion, reflections. | Everything drafted by Dec 7 |
| Dec 8 | Submit | |

**Cut order if behind:** emotion motions, then teachable tricks, then dials. Never cut: the working command path,
the honest-sensors test, the model comparison, the safety layer.

## Model comparison (measured)
Candidates: Qwen2.5-0.5B-Instruct, Qwen2.5-1.5B-Instruct, Llama-3.2-1B-Instruct, maybe SmolLM2-360M.
Measure: tokens/s, time to first token, peak RAM (with the app and MQTT running), and accuracy on a fixed command set
that includes refusals. Stretch: a laptop LoRA fine-tune of the smallest on a few hundred synthetic commands,
compared against the stock model.

## Risks to check early
1. **llama.cpp inside the App Lab container.** Unknown if a compiled build runs there. Fallbacks: run it on the
   board's Linux side as a separate service, or write a NumPy transformer for the smallest model (slow, but the best
   possible transformer movie).
2. **RAM/CPU with LLM + app + MQTT at once.** Measure in Stage 1. (Dropping the camera frees RAM and CPU.)
3. **The walker.** Four micro servos (2 lift, 2 swing), separate supply. Risks: foot friction, lift travel, wiring on
   the moving legs, CAD time. Mitigation: cardboard prototype before printing. Printer access still to confirm.
4. **Broker.** `test.mosquitto.org` has been down before. Mirror to a backup broker while developing.
5. **Time.** 9 days is tight, hence the cut order above.

## Open questions
- Servo model (SG90 / MG90S?) and 3D printer access? (count settled: 4)
- Does a compiled llama.cpp run on the board, and in which environment (App Lab container vs. board Linux)?

## Deliverable checklist
- [ ] Working command path (the course example, repeatedly)
- [ ] Model comparison table + reasoning
- [ ] Safety layer and refusal behavior, with tests
- [ ] 1-min system stop-action movie (no voice-over)
- [ ] 2-4 min transformer stop-action movie (voice-over)
- [ ] Notion page: intro paragraph, GitHub link, reflection questions, limitations/successes, next steps, CAD/replication
- [ ] Spell-check and grammar-check the page
