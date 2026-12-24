#!/usr/bin/env bash
# Live check, step 2 (run just before W): exporter, webhook receiver, one Prometheus + Alertmanager per config.
set -euo pipefail
cd "$(dirname "$0")/../.."
L=${LIVE:-/dev/shm/af/live}
BIN=${BIN:-/dev/shm/af/bin}
read -r S W K0 T0 CONFIGS < <(python3 -c "import json;d=json.load(open('$L/live.json'));print(d['seed'],d['W'],d['k0'],d['t0'],d['configs'])")
K1=$((K0 + ${HOURS:-2} * 120))
nohup python3 scripts/live/receiver.py 19500 "$L/notifications.jsonl" > "$L/receiver.log" 2>&1 &
echo $! > "$L/pids"
nohup python3 scripts/live/exporter.py --window "$L/offline/window.pkl" --from-step "$K0" --to-step "$K1" --sd-dir "$L/sd" > "$L/exporter.log" 2>&1 &
echo $! >> "$L/pids"
n=0
for c in $CONFIGS; do
  pp=$((19190 + n)); ap=$((19290 + n)); n=$((n + 1))
  sed "s#http://127.0.0.1:19500/#http://127.0.0.1:19500/$c/#" config/am-stock.yaml > "$L/$c/alertmanager.yml"
  cat > "$L/$c/prometheus.yml" <<YML
global: {scrape_interval: 30s, evaluation_interval: 30s, scrape_timeout: 10s}
rule_files: [$L/$c/$c-live.rules.yaml]
alerting:
  alertmanagers: [{static_configs: [{targets: ["127.0.0.1:$ap"]}]}]
scrape_configs:
- job_name: sim
  file_sd_configs: [{files: [$L/sd/plain.json]}]
- job_name: sim-honor
  honor_labels: true
  file_sd_configs: [{files: [$L/sd/honor.json]}]
YML
  nohup "$BIN/alertmanager" --config.file="$L/$c/alertmanager.yml" --storage.path="$L/$c/am" --web.listen-address=127.0.0.1:$ap \
    --cluster.listen-address= > "$L/$c/alertmanager.log" 2>&1 &
  echo $! >> "$L/pids"
  echo "$c prometheus=$pp alertmanager=$ap" >> "$L/ports"
done
# Prometheus starts once the exporter has built the week and written the first target files
for _ in $(seq 1 300); do [ -s "$L/sd/plain.json" ] && break; sleep 2; done
n=0
for c in $CONFIGS; do
  pp=$((19190 + n)); n=$((n + 1))
  nohup "$BIN/prometheus" --config.file="$L/$c/prometheus.yml" --storage.tsdb.path="$L/$c/data" --storage.tsdb.retention.time=100y \
    --web.listen-address=127.0.0.1:$pp > "$L/$c/prometheus.log" 2>&1 &
  echo $! >> "$L/pids"
done
echo "started at $(date -u +%T)"
