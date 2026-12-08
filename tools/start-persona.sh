#!/bin/sh
# (Re)create a SECOND, small language-model server on the board for CLARS's personality (the planner keeps port 8081 and its own container).
# It reuses the same container image as the planner, so there is nothing new to download.
# Usage on the board:  sh start-persona.sh [model-file-in-~/models]      (default: Qwen2.5-0.5B)
# From your PC:        python tools/unoq.py persona start
MODEL="${1:-qwen2.5-0.5b-instruct-q4_k_m.gguf}"

docker rm -f persona >/dev/null 2>&1
# -t 2: two of the four cores, so the planner (4 threads) is not starved if both ever run at once
# -c 1024: a small context is plenty for a short style prompt and keeps its memory use low
docker run -d --restart unless-stopped --name persona -p 8082:8082 \
  -v "$HOME/models:/models" \
  -e LD_LIBRARY_PATH=/opt/pkg-cpu/lib \
  --entrypoint /opt/pkg-cpu/bin/llama-server \
  ghcr.io/arduino/app-bricks/llamacpp-runner:0.13.0 \
  -m "/models/$MODEL" \
  -t 2 -c 1024 --parallel 1 --device none --host 0.0.0.0 --port 8082
echo "started the personality model server with $MODEL on port 8082"
