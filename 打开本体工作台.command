#!/bin/zsh
cd "$(dirname "$0")" || exit 1
STUDIO_URL='http://127.0.0.1:8766/studio#new'
if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8766/studio 2>/dev/null | grep -q '/static/studio/app.js'; then
  open "$STUDIO_URL"
  exit 0
fi
# Open only after the server is ready; starting it stays in this terminal.
(
  for attempt in {1..60}; do
    if curl --noproxy '*' -fsS --max-time 1 http://127.0.0.1:8766/studio 2>/dev/null | grep -q '/static/studio/app.js'; then
      open "$STUDIO_URL"
      exit 0
    fi
    sleep 0.5
  done
) &
exec bash scripts/run-cq2linkml.sh --web
