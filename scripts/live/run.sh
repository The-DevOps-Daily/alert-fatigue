#!/usr/bin/env bash
# Live check, all steps: prepare, offline record + query of the same week, start the live stack just
# before W, compare after the window, stop everything.
# usage: scripts/live/run.sh <seed> <W unix, on a UTC 2-hour boundary> <window start step, multiple of 240> <configs...>
# example (seed 1, the bad release on Thursday 14:10): scripts/live/run.sh 1 <W> 16080 kps-stock awesome-stock kps-slo
set -euo pipefail
cd "$(dirname "$0")/../.."
S=$1; W=$2; K0=$3; shift 3
. scripts/lib.sh
export AF_DIR BIN LIVE
HOURS=${HOURS:-2}
scripts/live/prepare.sh "$S" "$W" "$K0" "$@"
python3 scripts/30_record.py --work "$LIVE/offline"
scripts/query_all.sh "$LIVE/offline"
now=$(date +%s)
[ "$now" -lt $((W - 60)) ] || { echo "too late: W is in $((W - now)) s" >&2; exit 1; }
sleep $((W - 60 - now))
scripts/live/start.sh
sleep $((W + HOURS * 3600 + 120 - $(date +%s)))
python3 scripts/live/compare.py --live "$LIVE" --out results/live-check.json
xargs kill < "$LIVE/pids" || true
