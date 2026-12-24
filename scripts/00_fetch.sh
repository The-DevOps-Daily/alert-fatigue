#!/usr/bin/env bash
# Download Prometheus and Alertmanager into $BIN (default ~/.cache/alert-fatigue/bin) and, with RENDER=1,
# re-render the upstream rule files. Every download is checked against a SHA-256 pinned below (from the
# projects' official checksum files) before anything is extracted or run.
# The rendered rules are committed under rules/upstream/, so rendering is only needed to refresh them.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh
own_dir "$BIN"
ARCH=$(uname -m | sed 's/aarch64/arm64/;s/x86_64/amd64/')
case $ARCH in arm64|amd64) ;; *) echo "unsupported architecture: $ARCH" >&2; exit 1 ;; esac
PROM=3.17.0 AM=0.35.1 HELM=4.3.3 KPS=96.9.4
AWESOME=2f8c4f305d4aff226a76b6616051ad50e1a74aef
declare -A SHA=(
  [prometheus-$PROM.linux-amd64.tar.gz]=9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427
  [prometheus-$PROM.linux-arm64.tar.gz]=149efa3659ecb9b656f49ed1c3f6527e5d069730a0f7f54e072afa8f2377ae04
  [alertmanager-$AM.linux-amd64.tar.gz]=626bb9ae4486e14044705a6d6a0394f2ad8e3bf40df918f18f15b3d3775aa069
  [alertmanager-$AM.linux-arm64.tar.gz]=780c75de6941bcb31f2663679d190c9b62a714f5de5fb1e449213b4240e1279c
  [helm-v$HELM-linux-amd64.tar.gz]=6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
  [helm-v$HELM-linux-arm64.tar.gz]=4df87b2eb63600185b960efb3eb16524e4cc50a0165555943639fae4ca462637
  [kube-prometheus-stack-$KPS.tgz]=720eb76111998920ce0218228eef3073bc01e365a92d5adc4f78aac31477e86a
)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
fetch() {  # $1 = URL; saves to $T/<basename> and fails unless its SHA-256 matches the pinned one
  local f; f=$(basename "$1")
  curl -fsSL -o "$T/$f" "$1"
  echo "${SHA[$f]:?no pinned checksum for $f}  $T/$f" | sha256sum -c --quiet -
}
fetch "https://github.com/prometheus/prometheus/releases/download/v$PROM/prometheus-$PROM.linux-$ARCH.tar.gz"
fetch "https://github.com/prometheus/alertmanager/releases/download/v$AM/alertmanager-$AM.linux-$ARCH.tar.gz"
tar xzf "$T/prometheus-$PROM.linux-$ARCH.tar.gz" -C "$T"
tar xzf "$T/alertmanager-$AM.linux-$ARCH.tar.gz" -C "$T"
cp "$T/prometheus-$PROM.linux-$ARCH/prometheus" "$T/prometheus-$PROM.linux-$ARCH/promtool" "$T/alertmanager-$AM.linux-$ARCH/alertmanager" "$BIN/"
if [ "${RENDER:-0}" = 1 ]; then
  fetch "https://get.helm.sh/helm-v$HELM-linux-$ARCH.tar.gz"
  fetch "https://github.com/prometheus-community/helm-charts/releases/download/kube-prometheus-stack-$KPS/kube-prometheus-stack-$KPS.tgz"
  tar xzf "$T/helm-v$HELM-linux-$ARCH.tar.gz" -C "$T"
  export HELM_CACHE_HOME=$T/h HELM_CONFIG_HOME=$T/h HELM_DATA_HOME=$T/h
  # Render the pinned, checksummed chart archive; helm does not fetch anything.
  "$T/linux-$ARCH/helm" template kps "$T/kube-prometheus-stack-$KPS.tgz" --namespace monitoring > "$T/kps.yaml"
  python3 scripts/00_extract_kps.py "$T/kps.yaml" rules/upstream/kube-prometheus-stack-$KPS.rules.yaml config/alertmanager-kps-default.yaml
  for p in host-and-hardware/node-exporter kubernetes/kubestate-exporter prometheus-self-monitoring/embedded-exporter; do
    curl -fsSL "https://raw.githubusercontent.com/samber/awesome-prometheus-alerts/$AWESOME/dist/rules/$p.yml" \
      -o "rules/upstream/awesome-$(dirname $p)-$(basename $p).yml"
  done
fi
"$BIN/prometheus" --version | head -1
