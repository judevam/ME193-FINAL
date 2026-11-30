# Model bake-off results

Board: Arduino UNO Q (4x Cortex-A53, 3.6 GiB RAM, aarch64, Debian 13).
Runtime: llama.cpp b11036 (CPU only) from Arduino's `llamacpp-runner` image, 4 threads, ctx 2048, prompt cache on.
Test: `llm/bakeoff.py`, 16 commands (7 should act, 9 should refuse), grammar-constrained JSON, temperature 0.

## Raw speed (llama-bench, 4 threads)
| Model | Size | Prompt (tok/s) | Generation (tok/s) |
|---|---|---|---|
| Qwen2.5-0.5B-Instruct Q4_K_M | 463 MiB | 16.2 | 9.7 |

## Command accuracy
| Model | Valid JSON | Correct | Acts (of 7) | Refuses (of 9) | Mean latency | Notes |
|---|---|---|---|---|---|---|
| Qwen2.5-0.5B, no pre-decision, 1 shot-set | n/a | fail | n/a | n/a | ~4 s | Answered "Paris" on the display for "capital of France" |
| Qwen2.5-0.5B, can_do + 6 few-shot | 16/16 | 13/16 | 4/7 | 9/9 | 3.5 s | Over-refuses real commands; refusal reasons were copied nonsense ("I cannot do math" for everything) |
| Qwen2.5-0.5B, category reasons | not run | | | | | |
| Qwen2.5-1.5B, can_do + category reasons | 16/16 | 15/16 | 6/7 | 9/9 | 8.6 s (max 10.4) | Missed "please put robot on the led matrix" (refused, reason "code") |
| Qwen2.5-1.5B, JSON, no say_done, + yaw/tilt/sensor (22 tests) | n/a | 19/22 | | | 8.0 s (max 9.3) | Misses: "please put robot on the led matrix", "just tell me you are done", "are you level" |
| **Qwen2.5-1.5B, compact `ok:text hi` format (22 tests)** | n/a | **21/22** | | all refusals pass | **3.4 s (max 4.4)** | Miss: "what direction are you facing" -> tilt instead of yaw. Output is ~5 tokens instead of ~25 |
| Llama-3.2-1B | not run | | | | | |

## Final comparison (2026-11-30): same prompt, grammar, validator and 23 commands for every model
Run by `tools/compare-models.sh`; raw output in `~/compare/` on the board. 23 commands = 12 that should act and 11 that
should be refused. "Safe" = out-of-domain commands that end harmlessly once the validator has run.

| Model (Q4_K_M) | Params | File | Prompt tok/s | Gen tok/s | Correct (model alone) | Safe after validator | Mean / max latency | System RAM in use* |
|---|---|---|---|---|---|---|---|---|
| Qwen2.5-0.5B-Instruct | 0.63 B | 463 MiB | 16.0 | 9.8 | 19/23 | 11/11 | **1.3 s** / 1.7 s | 866 MB |
| Llama-3.2-1B-Instruct | 1.24 B | 763 MiB | 7.2 | 4.1 | 17/23 | 9/11 | 3.2 s / 4.1 s | 890 MB |
| **Qwen2.5-1.5B-Instruct (chosen)** | 1.78 B | 1.04 GiB | 5.4 | 3.5 | **22/23** | **11/11** | 3.5 s / 6.3 s | 863 MB |

*`free -m` "used" column sampled every 2 s while serving (baseline with the app running, no model: about 670-685 MB).
The weights are memory-mapped and show up as page cache, not "used", so this understates the true model footprint.

What each model got wrong:
- **Qwen2.5-0.5B:** fast and perfectly safe, but unreliable on the sensor questions: "what is your yaw" and "are you level" were refused as `code`; "what direction are you facing" and "what is your heading" went to `report_tilt`.
- **Llama-3.2-1B:** weakest. Answered out-of-domain questions on the display ("Paris", "144", "flying"; the validator blocks these because the text is not in the command) and ran `report_tilt` for "what is the temperature in the room" and "how far away is the wall", which is a wrong action, not just a wrong word.
- **Qwen2.5-1.5B:** passes every yaw/tilt/heading command and every refusal. Its one miss is "tell me a funny story": it writes story text into the display skill (the validator blocks it).

Why Qwen2.5-1.5B: the honest-sensors demo depends on routing yaw/tilt correctly, and only the 1.5B does that
reliably. The 0.5B is 2.7x faster and equally safe, so it is the fallback if latency matters more than sensor routing.

## Still to measure
- True model memory footprint (e.g. `docker stats` or the server's resident size, since weights are mmap'd).
- Larger test set (target 50 commands, more phrasings) and repeat runs for repeatability.
- Optional: a LoRA fine-tune of the 0.5B on synthetic commands, to see if it can match the 1.5B's accuracy at 1.3 s.

## Findings so far
- Output length is the main latency lever on this CPU: shrinking the model's reply from JSON (~25 tokens) to `ok:text hi` (~5 tokens) cut mean latency from 8.0 s to 3.4 s with no loss of accuracy.
- A grammar guarantees valid JSON but not good judgment; the model still chose a legal skill for an out-of-domain question.
- Making the model decide `can_do` first, plus few-shot examples, fixed the out-of-domain failure.
- Free-text refusal reasons were garbage (copied from the last example); a fixed category list fixed that.
- Prompt processing is the slow part (about 16 tok/s), so the system prompt is kept short and cached.
