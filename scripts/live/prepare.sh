#!/usr/bin/env bash
# Live check, step 1: generate the week so that the chosen window starts at wall-clock time W,
# backfill the full week for the offline pipeline, and give each live Prometheus only the history before W.
# usage: scripts/live/prepare.sh <seed> <W unix, on a 2-hour boundary> <window start step> <configs...>
set -euo pipefail
cd "$(dirname "$0")/../.."
S=$1; W=$2; K0=$3; shift 3
L=${LIVE:-/dev/shm/af/live}
T0=$((W - K0 * 30))
mkdir -p "$L"
echo "{\"seed\": $S, \"W\": $W, \"k0\": $K0, \"t0\": $T0, \"configs\": \"$*\"}" > "$L/live.json"
python3 scripts/10_generate.py --seed "$S" --work "$L/offline" --t0 "$(date -u -d @"$T0" +%Y-%m-%dT%H:%M:%SZ)" --results "$L/truth" --tsdb "$L/offline/tsdb" --window "$K0" "$((K0 + ${HOURS:-2} * 120))"
for c in "$@"; do
  mkdir -p "$L/$c/data"
  for b in "$L"/offline/tsdb/*/; do
    max=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['maxTime'])" "$b/meta.json")
    [ "$max" -le $((W * 1000)) ] && cp -al "$b" "$L/$c/data/"
  done
  python3 scripts/45_render_rules.py --config "$c" --out "$L/$c" --with-recording
  echo "$c: $(ls "$L/$c/data" | wc -l) history blocks"
done
