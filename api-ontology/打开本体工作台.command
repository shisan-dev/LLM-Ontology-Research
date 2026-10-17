#!/bin/zsh
cd "$(dirname "$0")" || exit 1
if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8765/ 2>/dev/null | grep -q '<title>本体工作台'; then
  open http://127.0.0.1:8765/
  exit 0
fi
conda run --no-capture-output -n ontology-llm python web_server.py --open
