#!/bin/sh
# Compare models on the board: raw speed (llama-bench), accuracy + latency (llm/bakeoff.py),
# and system RAM in use while the model is serving (sampled every 2 s).
# Usage: sh compare-models.sh model1.gguf model2.gguf ...     (files must be in ~/models)
# Results land in ~/compare/<model>/ ; the LLM server is restored to the default model at the end.
IMG=ghcr.io/arduino/app-bricks/llamacpp-runner:0.13.0
mkdir -p ~/compare
rm -f ~/compare/done.txt

for M in "$@"; do
  N=$(basename "$M" .gguf)
  OUT=$HOME/compare/$N
  rm -rf "$OUT"; mkdir -p "$OUT"

  echo "== $N: llama-bench"
  docker rm -f llm >/dev/null 2>&1
  sleep 2
  free -m | awk '/Mem:/{print $3}' > "$OUT/ram_baseline_mb.txt"
  docker run --rm -v "$HOME/models:/models" -e LD_LIBRARY_PATH=/opt/pkg-cpu/lib \
    --entrypoint /opt/pkg-cpu/bin/llama-bench "$IMG" \
    -m "/models/$M" -t 4 -p 64 -n 32 > "$OUT/bench.txt" 2>&1

  echo "== $N: server + bakeoff"
  sh "$HOME/start-llm.sh" "$M" >/dev/null
  i=0
  until curl -sf http://localhost:8081/health >/dev/null || [ "$i" -ge 90 ]; do sleep 2; i=$((i+1)); done
  ( while true; do free -m | awk '/Mem:/{print $3}' >> "$OUT/ram_samples.txt"; sleep 2; done ) &
  SAMPLER=$!
  python3 "$HOME/bakeoff.py" > "$OUT/bakeoff.txt" 2>&1
  kill "$SAMPLER" 2>/dev/null
  sort -n "$OUT/ram_samples.txt" | tail -1 > "$OUT/ram_peak_mb.txt"
done

sh "$HOME/start-llm.sh" >/dev/null   # restore the default model for the robot
echo "ALL DONE" > ~/compare/done.txt
