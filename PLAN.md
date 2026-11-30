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
- **Hardware:** Arduino UNO Q, 4 GB RAM shared with Linux, web page, camera. CPU is 4x Cortex-A53, no useful GPU.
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
2. **Honest sensors.** Every number (yaw, tilt, steps, finger count) comes from a skill, never from the model's
   text. Evidence: a side-by-side test of a plain LLM making up a yaw value vs. this robot reading the IMU or
   saying "I can't measure that".
3. **Teachable tricks.** "When someone gets close, back up and look worried. Call it spooked." The LLM compiles
   that into a saved macro that runs without the model afterward and can be called by name.
4. **Emotion through motion.** BB-8-style moods: the model outputs a mood, fixed motion and LED-matrix patterns play.
Later ideas if there is time: named places (dead reckoning + AprilTags).

## Architecture
```
MQTT cmd -> LLM (grammar-constrained JSON) -> validator + safety layer -> skills -> MQTT reply + /status
              ^ dials: humor -> temperature/prompt, caution -> speed limits, honesty -> refuse vs guess
```
- JSON grammar (llama.cpp GBNF) forces valid output, e.g. `{"plan":[{"skill":"led_text","text":"Hi"},{"skill":"say_done"}]}`.
- Explicit `unsupported` skill: "I can't do that, but I can do X".
- Skills: LED text/animations, IMU (yaw, tilt, accel), steps/heading (from Campus Nav), camera finger count
  (from Finger Lock), servo moves (walk, turn, look), status, done.
- Safety: whitelist, argument clamping, keyword `stop` handled before the LLM, watchdog on motion, servos off
  if the IMU reports a fall.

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
Measure: tokens/s, time to first token, peak RAM (with camera running too), and accuracy on a fixed command set
that includes refusals. Stretch: a laptop LoRA fine-tune of the smallest on a few hundred synthetic commands,
compared against the stock model.

## Risks to check early
1. **llama.cpp inside the App Lab container.** Unknown if a compiled build runs there. Fallbacks: run it on the
   board's Linux side as a separate service, or write a NumPy transformer for the smallest model (slow, but the best
   possible transformer movie).
2. **RAM/CPU with camera + LLM at once.** Measure in Stage 1.
3. **The walker.** TARS-style walking needs enough servo torque and a separate servo supply. Needs: servo type/count,
   printer access (open question).
4. **Broker.** `test.mosquitto.org` has been down before. Mirror to a backup broker while developing.
5. **Time.** 9 days is tight, hence the cut order above.

## Open questions
- Servos available (type, torque, count)? 3D printer access?

## Deliverable checklist
- [ ] Working command path (the course example, repeatedly)
- [ ] Model comparison table + reasoning
- [ ] Safety layer and refusal behavior, with tests
- [ ] 1-min system stop-action movie (no voice-over)
- [ ] 2-4 min transformer stop-action movie (voice-over)
- [ ] Notion page: intro paragraph, GitHub link, reflection questions, limitations/successes, next steps, CAD/replication
- [ ] Spell-check and grammar-check the page
