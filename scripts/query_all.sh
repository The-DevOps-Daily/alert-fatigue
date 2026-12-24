#!/usr/bin/env bash
# Start Prometheus on a seed's TSDB and evaluate every alerting rule file (cached per rule).
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh
W=$1
prom_start "$W/tsdb"
trap prom_stop EXIT
python3 scripts/40_query.py --work "$W" rules/upstream/*.y*ml rules/slo/slo-alerts.yaml > "$W/query.log"
tail -1 "$W/query.log"
