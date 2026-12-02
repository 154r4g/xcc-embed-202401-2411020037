#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
python3 src/exp4_gateway.py --simulate --seed-history --http-port 8765 &
sleep 2
if command -v xdg-open >/dev/null 2>&1; then
  xdg-open http://127.0.0.1:8765
else
  open http://127.0.0.1:8765
fi
wait
