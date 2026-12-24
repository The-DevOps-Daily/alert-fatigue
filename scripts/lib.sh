# shared helpers; source me
BIN=${BIN:-/dev/shm/af/bin}
PROM_PORT=${PROM_PORT:-19090}
prom_start() {  # $1 = tsdb dir
  if curl -sf "http://127.0.0.1:$PROM_PORT/-/ready" > /dev/null; then
    echo "port $PROM_PORT is already serving a Prometheus; refusing to query the wrong TSDB" >&2; return 1
  fi
  "$BIN/prometheus" --config.file="$(dirname "${BASH_SOURCE[0]}")/../config/prometheus-offline.yml" \
    --storage.tsdb.path="$1" --storage.tsdb.retention.time=100y \
    --query.lookback-delta=20s --query.max-samples=200000000 \
    --web.listen-address=127.0.0.1:$PROM_PORT --log.level=warn > "$1/../prometheus.log" 2>&1 &
  PROM_PID=$!
  for _ in $(seq 1 600); do
    kill -0 "$PROM_PID" 2>/dev/null || { echo "prometheus exited" >&2; tail -5 "$1/../prometheus.log" >&2; return 1; }
    curl -sf "http://127.0.0.1:$PROM_PORT/-/ready" > /dev/null && return 0
    sleep 1
  done
  echo "prometheus did not become ready" >&2; prom_stop; return 1
}
prom_stop() { kill "$PROM_PID" 2>/dev/null || true; wait "$PROM_PID" 2>/dev/null || true; }
