#!/usr/bin/env bash
# Run every stage for one seed. $WORK (default $AF_DIR/work) holds the TSDB and intermediate files (~150 MB per seed).
# usage: scripts/run_seed.sh 2
set -euo pipefail
cd "$(dirname "$0")/.."
S=$1
. scripts/lib.sh
own_dir "$WORK"
W=$WORK/seed-$S
[ -d "$W/tsdb" ] || { python3 scripts/10_generate.py --seed "$S" --work "$W" --tsdb "$W/tsdb"; python3 scripts/30_record.py --work "$W"; }
scripts/query_all.sh "$W"
python3 scripts/score_all.py --work "$W" --seed "$S"
