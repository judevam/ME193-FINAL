#!/bin/sh
# (Re)create the language-model server container on the board.
# --restart unless-stopped: Docker brings it back after a crash or a board reboot.
# Usage: sh start-llm.sh [model-file-in-~/models]     (default: Qwen2.5-1.5B)
MODEL="${1:-qwen2.5-1.5b-instruct-q4_k_m.gguf}"

docker rm -f llm >/dev/null 2>&1
docker run -d --restart unless-stopped --name llm -p 8081:8081 \
  -v "$HOME/models:/models" \
  -e LD_LIBRARY_PATH=/opt/pkg-cpu/lib \
  --entrypoint /opt/pkg-cpu/bin/llama-server \
  ghcr.io/arduino/app-bricks/llamacpp-runner:0.13.0 \
  -m "/models/$MODEL" \
  -t 4 -c 2048 --parallel 1 --device none --host 0.0.0.0 --port 8081
echo "started llm with $MODEL"
