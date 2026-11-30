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

## Still to measure
- Peak RAM per model (`free -h` while serving).
- 0.5B and Llama-3.2-1B on the current grammar.
- Larger test set (target 50 commands) and repeat runs for repeatability.

## Findings so far
- Output length is the main latency lever on this CPU: shrinking the model's reply from JSON (~25 tokens) to `ok:text hi` (~5 tokens) cut mean latency from 8.0 s to 3.4 s with no loss of accuracy.
- A grammar guarantees valid JSON but not good judgment; the model still chose a legal skill for an out-of-domain question.
- Making the model decide `can_do` first, plus few-shot examples, fixed the out-of-domain failure.
- Free-text refusal reasons were garbage (copied from the last example); a fixed category list fixed that.
- Prompt processing is the slow part (about 16 tok/s), so the system prompt is kept short and cached.
