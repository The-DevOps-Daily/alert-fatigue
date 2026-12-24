#!/usr/bin/env bash
# Stage 2: build a Prometheus TSDB from the per-day OpenMetrics files with promtool.
# usage: scripts/20_backfill.sh $WORK/seed-1
set -euo pipefail
W=$1
BIN=${BIN:-/dev/shm/af/bin}
rm -rf "$W/tsdb" && mkdir -p "$W/tsdb"
for f in "$W"/om/chunk-*.om.gz; do
  gunzip -c "$f" > "$W/chunk.om"
  "$BIN/promtool" tsdb create-blocks-from openmetrics --max-block-duration=2h "$W/chunk.om" "$W/tsdb" > /dev/null
  rm -f "$W/chunk.om"
  [ "${KEEP_OM:-0}" = 1 ] || rm -f "$f"
done
echo "backfilled $(ls "$W"/tsdb | wc -l) blocks"
du -sh "$W/tsdb"
