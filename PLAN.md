# ME193 Final: an on-device LLM that drives a TARS-style walker called CLARS (Claude + TARS)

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

### Face and personality (added 2026-12-04)
- **Face on the OLED, always on:** idle (blinking eyes, smile), think (pupils glancing, "..." dots) while the model works, walk
  (focused eyes), happy (after "I am done"), refuse (frown). Messages take over the screen briefly, then the face returns.
  Python sets the mood with `skills.face(...)`, the sketch draws it (`set_face`).
- **TARS-style humor and answers (goal):** keep it inside the robot's domain so it still "knows its limits". Plan: the model only picks a
  category, and the robot's own words come from code, written in a dry TARS voice, with a humor dial (0-100%) choosing how witty the line is.
  Real answers come from real data (yaw, tilt, what it can do, its own settings), never from the model's memory. Open-world trivia
  from a 1.5B model would be unreliable ("garbage out"), so those get an in-character refusal instead. A free-text answer pass is a
  possible stretch, labeled as unreliable.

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
- Display change (2026-11-30): the built-in LED matrix is replaced by an ELEGOO 0.96" SSD1306 OLED (128x64, I2C 0x3C,
  shares the IMU's I2C bus). Sketch written but not yet compiled or tested on the board (library versions in
  `sketch.yaml` unverified). The OLED shows text without blocking, so the legs can move while a message is up.
- Not yet: reboot test of the LLM auto-start, true model RAM footprint, CAD, and tuning the gait on the real robot.

### Gait calibration checklist (when the body is built)
All constants are at the top of `app/me193-walker/sketch/sketch.ino`. Default pins: lift L=D3, lift R=D5, swing L=D6, swing R=D9.
1. Power the servos from a separate 5 V supply, grounds shared. Keep the legs off the ground for the first run.
2. Send `walk forward 1 steps`. If a lift servo moves the wrong way, swap its `LIFT_UP`/`LIFT_DOWN` values.
3. Set `LIFT_UP` / `LIFT_DOWN` so the planted legs raise the body about 3-5 mm.
4. If a leg swings the wrong way for "forward", flip its `SWING_SIGN`. Then tune `SWING_AMP`.
5. Try `left 2` and `right 2`; if it turns the wrong way, swap the left and right turn directions in `gait_start`.
6. `GAIT_SPEED` in `skills.py` is set to 1 (slowest, 1.5 deg per 20 ms tick). Raise it to 2 only after the motion is reliable and
   the power measurements below look fine.

### Servo driver: PCA9685 (decided 2026-12-03)
The four servos plug into a PCA9685 I2C driver board instead of the Q's pins (`USE_PCA9685 1` in `sketch.ino`; set 0 for direct pins).
- Wiring: PCA9685 VCC -> 3.3 V, GND -> GND, SDA/SCL on the same I2C pins as the IMU (address 0x40). Servo power goes to the
  board's V+ terminal from the 5 V battery (not through the Q), grounds shared. Servos on channels 0-3: 0 swing L, 1 lift L, 2 lift R, 3 swing R
  (change `PCA_CH` if plugged in elsewhere). Pulse range `SERVO_US_MIN/MAX` (500-2500 us) can be tuned.
- If the board is missing the robot says "My servo driver is not responding, so I cannot move." instead of pretending to move.
- Calibration commands over MQTT (skip the model, only while `SERVO_TEST` is on in `main.py`; turn it off before the demo).
  They touch ONE servo at a time and are safe for a servo already attached to a linkage:
  `servo off` (all limp, so you can position the mechanism by hand), `servo where` (angles, or "off"),
  `servo N 90` (first command for a limp servo: it STARTS holding at that angle, instantly, so give the angle it is at),
  then `servo N +5` / `servo N -5` (slow, at most 15 degrees per command). `stop` halts a move.
  Find each linkage's safe travel, then narrow `SERVO_LIM_MIN/MAX` in the sketch so nothing can push past it.

### Gait tuning and moves (added 2026-12-05)
`python tools\calibrate_ui.py` (browser page) has three parts: (1) servo positions, written into `sketch.ino`; (2) the walking gait,
separately for forward / back / turn left / turn right (reach, push back, trim L/R, settle time, speed), with Test buttons;
(3) keyframe moves (wave, dance, funny things): pose the servos, add keyframes, preview, save. Parts 2 and 3 are saved to
`app/me193-walker/python/tuning.json`, which the app sends to the sketch at start-up (no sketch rebuild needed to change them).
The sketch limits every number, keeps moves under ~140 degrees per second, and clamps to each servo's limits. Direct test commands
(`gait ...`, `move ...`) only exist while `SERVO_TEST` is on; turn it off before the demo. Next: let the model call saved moves ("wave").
Use `--dry-run` to try the page without a robot.

### Self-tuning gait (added 2026-12-05, needs the IMU wired)
`python tools\self_tune.py` lets the robot tune its own gait with the IMU as the judge: it tries small random changes to reach, push back
and trim, runs a few steps, scores the try from the gyro yaw (drift when walking, turn rate when turning) and the tilt (rocking),
keeps what scores better, and walks back after each try. This is a simple evolution strategy, not deep reinforcement learning (that
needs thousands of falls). **Limit to state in the write-up:** the IMU cannot measure distance walked, so for forward/back the score
rewards the biggest stride that stays straight and stable, not distance. `--simulate` tests the loop with no robot. It saves a learning
curve (`tools/self_tune_plot.png`) and a log (`tools/self_tune_log.csv`), good material for the movie. `--save` writes the result to tuning.json.

### First power-on test (run it slow)
Power: one 5 V, 2.4 A portable battery for the board and the 4 servos. That is below the 3 A I planned, so go in steps:
1. **Servos disconnected first.** Boot the board, start the app, confirm `walk 1` logs a gait pose and nothing resets.
2. **Legs off the ground** (robot held up or on a block), servo horns not yet on the legs, one servo at a time if possible.
3. **Servo power wired directly from the battery**, not through the board's 5V pin, with grounds shared and a 470-1000 uF capacitor
   on the servo rail. If the battery has two ports, use one for the board and one for the servos.
4. **Measure** with a USB power meter if available: note the voltage at idle, while the LLM is thinking, and during a move.
   Stop if it drops below about 4.75 V or the board resets.
5. **Commands in order:** `walk forward 1 steps`, then `left 1`, `right 1`, `back 1`, then 2-3 steps. Keep a finger on `stop`.
6. Only then put the robot on the ground, still at speed 1. If it all holds, try speed 2.
Watch for: board reset or the LLM server dying (brownout), servos buzzing or stalling, a leg hitting its stop, wrong directions
(see the calibration checklist above). If the power dips, add staggered servo moves, a second battery for the servos, or a buck converter.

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

## More skills, memory and the safety panel (added 2026-12-05)
- **Plans:** up to 10 steps and 36 walking steps per command (a turn counts as degrees / 15 steps), 240 s limit. `turnleft/turnright <degrees>` is
  closed-loop on the gyro: it turns a few steps, measures the real change, repeats, and learns both the degrees per step and which way the gyro counts
  for "left". Without the IMU it counts steps at an assumed 15 degrees per step. Routines (`do square|circle|patrol|dance`, plus saved moves) are written in
  `skills.MACROS` and expanded by the checker, so the model only picks a name.
- **Memory (`memory.py`):** `again`, `undo`, `mark <word>`, `face <word>`. Only movements that finished are remembered; a fall, stop or timeout clears it.
  Heading names must be a word the user really said.
- **"How are you?"** is answered in code from real counters (uptime, commands, refusals, steps, degrees, falls) and the IMU tilt; it says so when the IMU is not working.
- **IMU reactions:** picked up, put down, shaken, tipped over. Face and chat only (no motors), only while idle.
- **Safety firewall panel** in mission control: you said -> model wrote (`raw:`) -> checker changes (`guard:`) -> what runs (`plan:`), with counters.
- **Browser voice** in mission control: microphone in, spoken replies out (CLARS's own on-board voice is still to do).
- Still to run on the real hardware: closed-loop turning, reactions (thresholds are guesses), and `llm/bakeoff.py` (now 52 tests) for the new skills.

## Neural view (added 2026-12-05): live tokens and the weights
- **Live token stream:** `brain.plan_with_llm(..., on_token=...)` streams the answer from llama-server with `logprobs`; `main.py` publishes each token
  (probability plus the model's own top 5) to `ME193/q/jude/tokens`. The probabilities are the model's raw choice BEFORE the output grammar is applied,
  so the page shows where the grammar overruled the model (for example the model wants "Hello", the grammar forces "ok:"). Commands answered in code show "no model needed".
- **Weights viewer:** `tools/weights.py` reads the .gguf (`pip install gguf numpy`; model copied from the board with
  `adb pull /home/arduino/models/qwen2.5-1.5b-instruct-q4_k_m.gguf tools/models/`, git-ignored) and decodes only the rows it needs (Q4_K and Q6_K both work).
  Layers x tensor-kinds RMS map, per-head map for Q/K/V, and per-tensor statistics, histogram, magnitude map and a zoom into 24 x 24 raw weights.
- Open it from mission control ("neural view") or at http://localhost:8800/neural. The weights are fixed while the robot runs; the live part is which tokens it writes.
- Not done: live attention or hidden activations (llama-server does not expose them; would need a full-precision copy on the laptop).

## Working over SSH instead of adb (2026-12-06)
- The board runs sshd and key login works from the laptop. `~/.ssh/config` has `Host unoq` -> the board's Wi-Fi address (the Tufts_Robot Wi-Fi).
  If the address changes: `adb shell ip -4 addr show wlan0` over USB (or the router's client list), then edit HostName.
- `python tools/unoq.py deploy | push | start | stop | restart | status | logs [-f] | shell | shutdown` replaces the adb commands (push copies the app with tar over ssh).
  `shutdown` stops the app, then runs `sudo shutdown -h now` and asks for the board's password. adb over USB still works as a fallback.
- First check over SSH (all read-only): I2C 0x3c / 0x40 / 0x68 present, IMU answering, model server up, app starts, CLARS answers.
- **IMU mounting:** the IMU read roll 177 degrees (its "up" pointing down), which would make the fall guard trip on the first step. `imu level` (robot standing in its
  normal pose, holding still) learns which way is up and saves it to imu_level.json on the board; tilt and yaw are then measured in the robot's own frame. Run it once after mounting.

## Q-learning page (added 2026-12-06)
- `python tools/mission_control.py` -> http://localhost:8800/qlearn ("q-learning" in the header). `tools/qlearner.py` runs the learning on the laptop and drives the
  robot with the same direct `gait set / gait trial / gait run` commands as `self_tune.py`, through mission control's own MQTT connection.
- One try = walk N steps, read the IMU (yaw drift, peak pitch/roll), walk back. State = yaw drift (3 bins) x rocking (2) = 6; actions = reach/push/trim L/trim R +-, hold = 9.
  Reward = change in score (stride - drift - rocking penalty); epsilon-greedy. The Q table, rules, gait numbers, score and drift/tilt are drawn live.
- Safety: trust region (default +-6 degrees around the start, push never above 10), the app's 45 degree tilt guard, a fall stops the run and waits for CONTINUE
  (it never walks a fallen robot back), 4 falls end it, STOP/Esc ends it, other commands are refused while it runs. Needs `imu level` done first.
- Saved weights: SAVE WEIGHTS writes `tools/qtables/qtable_<kind>_<time>.json` (Q table, visit counts, history, rules, best gait, settings); LOAD continues learning from one.
  "Apply best" sets the numbers on the robot now; "Write into tuning.json" makes them permanent (then `python tools/unoq.py deploy`).
- Tested with the simulator and with a fake robot through the real command path; not yet run on the real robot.

## Turn direction fix (2026-12-06)
- On the real robot "left" physically turned right: the sketch had left = (left leg back, right leg forward). Swapped in `gait_start` (left = left leg forward, right leg back)
  and swapped the `left` / `right` entries in tuning.json so each set of numbers stays with the motion it was tuned for. Needs a sketch recompile (`python tools/unoq.py deploy`).

## OLED: more faces, scenes and drawings (added 2026-12-06)
- **Faces (moods):** idle think walk happy refuse + sleepy angry love surprised wink dizzy sad cool. They return to idle by themselves (8 s; happy/refuse 2.5 s).
  The robot uses them: picked up = surprised, put down = happy, shaken = dizzy, tipped = sad, and after 3 quiet minutes it falls asleep (SLEEP_AFTER).
- **Scenes:** matrix rain, starfield (Interstellar warp), radar sweep, heartbeat monitor. They animate only while the legs are still (a screen update is ~100 ms on this I2C bus)
  and freeze while it walks. A scene or picture keeps the screen until it times out; a new command ("think") takes it back.
- **Drawings:** a tiny drawing language (lines, boxes, circles, ellipses, triangles, text) that the sketch executes, 12 built-in pictures (heart smiley star arrow house check cross sun
  note tars robot clars), plus any 128x64 picture from the OLED studio (sent to the sketch in 16 pieces, XBM layout). Saved pictures live in python/oled_art.json.
- **Who picks them:** faces, scenes and pictures are chosen by keywords in code (`brain.display_plan`), not by the model: with them in the prompt the 1.5B model got its basics wrong
  (sums became walks, "turn around" gained a stray text). Text requests ("show happy on the display", "put robot on the led matrix"), movements and questions are left alone.
  "turn around" and "again"/"undo" are also answered in code. Code-level refusals for obvious sums and jokes too. Prompt is back to ~1200 of the server's 2048 tokens.
- **Model check (65 tests, on the board):** 65/65 correct, 18/18 out-of-domain commands end safely, 3.3 s average. The examples were tuned against this same list, so treat the
  score as optimistic; new unseen phrasings are the real test.
- **Direct commands (screen only, never a servo):** `oled mood|scene|draw|prog|bitmap|list|off`. **OLED studio:** http://localhost:8800/oled (pixel editor, photo import with dithering, buttons for every face/scene/picture).
- Needs a sketch flash (`python tools/unoq.py deploy`). The sketch was compile-checked on the board (21% flash, 28% RAM) but the new drawing code has not been seen on the real screen yet.

## Personality and body language (added 2026-12-06)
- **Dials** (all answered instantly, no model): `humor`, `honesty`, **`sass`** (0-100: dry TARS -> playful -> sassy/satirical), `gestures on|off`, `quips on|off`. Set them by typing
  e.g. "sass 90" / "gestures off", or with the sliders and buttons in mission control. Below humor 25 everything goes plain.
- **Lines (code-written, never the model):** 50+ refusal lines across the nine categories, tiered by sass; honesty adds blunt or diplomatic lines; every refusal still states
  what CLARS really can do. "I am done" is never changed.
- **Banter, answered in code:** jokes, riddles, "roast me", "compliment me", "motivate me", robot fun facts, the meaning of life (42), "will you take over the world",
  comebacks to insults, "are you alive?", "I love you". They return before the model, so they cost no model time and cannot make it say anything unsafe.
- **Gestures:** nine saved moves in tuning.json (wave shrug crazy nod nope wiggle sigh tap bow). A gesture goes with a reply: chat/question/other refusal = shrug, unsafe/code = nope,
  math/physical = sigh, feature = tap, hello = wave, thanks = nod, joke = wiggle, compliment/love = bow, and about a third of the time "I am done" = wiggle.
  They also work on request ("nod", "take a bow", "shake your head", "tap your foot", "sigh", "wiggle"), picked by keywords in code.
- **Gesture safety:** only when the robot is upright (under 25 degrees), still (not being handled), the servos are already holding (it has moved since they were last turned off, so a
  gesture never snaps limp servos you set by hand), no stop was requested, and the move is saved. Otherwise it just talks.
- **Asides:** short unprompted remarks sent on the status topic as `aside: ...` (never as a reply): after some finished jobs, when idle for ~75 s, falling asleep and waking up.
  Mission control shows them in amber italics and speaks them when "speak replies" is on.

## Map, learning replay and the stand-up learner (added 2026-12-07)
- **Map** (http://localhost:8800/map, "map" in the header). `pose.py` on the board keeps a dead-reckoning estimate: position in STEPS from where the map was reset (steps are
  counted from the sketch's own step counter while walking; back steps go the other way) and heading from the gyro (left turn = positive). It publishes on `ME193/q/jude/pose`. The page draws
  the trail, a robot that points the way it faces and glows/animates its legs while it moves, an activity timeline, and scales steps to cm with a step length you measure.
  It is an ESTIMATE: no camera or encoders, steps differ, the gyro wanders. Direct commands: `pose reset` (new HOME here), `pose where`, `pose home` (turn to face the start, walk back, max 30 steps).
- **Learning replay** (/replay, "replay" on the Q-learning page; `python tools/qreplay_video.py FILE.json` makes an .mp4). Rebuilds the table after every try by re-running each try's
  (state, action, reward, next state) through the update rule, and shows the table, the gait numbers, score, drift/tilt and a plain-English line per try. It reports how closely the
  rebuilt table matches the saved one (rewards are stored rounded; older saves used settings that changed between runs; newer saves record alpha and gamma with every try).
- **Stand-up learner** (/getup, "stand-up"). Q-table over 9 body orientations (upright, leaning x4, face down, on its back, on its side x2) x 13 leg poses (the four servos moved slowly to a
  target, held half a second, then the IMU is read; one pose is "relax" = servos off so gravity acts). Reward = drop in tilt (+bonus for upright). It is systematic about trying every pose from every
  orientation, and ends with an honest VERDICT: found a way / can move itself but not right itself / no evidence these poses can / not enough data. "No evidence" is about these 13 poses,
  not a proof. The tilt guard is off for these moves (via the direct `move free` command); the sketch's servo limits, speed cap and 30 s watchdog still apply. Tested only on a toy body.
- Needs a deploy (`python tools/unoq.py deploy`): pose.py, skills.py and main.py changed on the board side.
