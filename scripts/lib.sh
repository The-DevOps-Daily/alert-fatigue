# shared helpers; source me
# Binaries and work data live under AF_DIR, a directory owned by you (default ~/.cache/alert-fatigue).
# Point AF_DIR at a tmpfs directory you own for speed; never at a shared path like /dev/shm itself.
AF_DIR=${AF_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/alert-fatigue}
own_dir() {  # create $1 with mode 0700 and refuse anything that is not a real directory owned by us
  mkdir -p "$1" && chmod 0700 "$1" 2>/dev/null
  if [ -L "$1" ] || [ ! -d "$1" ] || [ ! -O "$1" ]; then
    echo "refusing $1: not a directory owned by $(id -un)" >&2; exit 1
  fi
}
own_dir "$AF_DIR"
BIN=${BIN:-$AF_DIR/bin}
WORK=${WORK:-$AF_DIR/work}
LIVE=${LIVE:-$AF_DIR/live}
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
