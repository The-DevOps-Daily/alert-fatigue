#!/usr/bin/env bash
# Download Prometheus, Alertmanager (checksums verified) and re-render the upstream rule files.
# The rendered rules are committed under rules/upstream/, so rendering is only needed to refresh them.
set -euo pipefail
cd "$(dirname "$0")/.."
BIN=${BIN:-/dev/shm/af/bin}
ARCH=$(uname -m | sed 's/aarch64/arm64/;s/x86_64/amd64/')
PROM=3.17.0 AM=0.35.1 HELM=4.3.3 KPS=96.9.4
AWESOME=2f8c4f305d4aff226a76b6616051ad50e1a74aef
T=$(mktemp -d)
mkdir -p "$BIN"
for p in "prometheus $PROM" "alertmanager $AM"; do
  set -- $p
  base=https://github.com/prometheus/$1/releases/download/v$2
  curl -sSL -o "$T/$1.tgz" "$base/$1-$2.linux-$ARCH.tar.gz"
  sum=$(curl -sSL "$base/sha256sums.txt" | grep "$1-$2.linux-$ARCH.tar.gz" | cut -d' ' -f1)
  echo "$sum  $T/$1.tgz" | sha256sum -c -
  tar xzf "$T/$1.tgz" -C "$T"
done
cp "$T/prometheus-$PROM.linux-$ARCH/prometheus" "$T/prometheus-$PROM.linux-$ARCH/promtool" "$T/alertmanager-$AM.linux-$ARCH/alertmanager" "$BIN/"
if [ "${RENDER:-0}" = 1 ]; then
  curl -sSL "https://get.helm.sh/helm-v$HELM-linux-$ARCH.tar.gz" | tar xz -C "$T"
  export HELM_CACHE_HOME=$T/h HELM_CONFIG_HOME=$T/h HELM_DATA_HOME=$T/h
  "$T/linux-$ARCH/helm" repo add pc https://prometheus-community.github.io/helm-charts > /dev/null
  "$T/linux-$ARCH/helm" template kps pc/kube-prometheus-stack --version $KPS --namespace monitoring > "$T/kps.yaml"
  python3 scripts/00_extract_kps.py "$T/kps.yaml" rules/upstream/kube-prometheus-stack-$KPS.rules.yaml config/alertmanager-kps-default.yaml
  for p in host-and-hardware/node-exporter kubernetes/kubestate-exporter prometheus-self-monitoring/embedded-exporter; do
    curl -sSL "https://raw.githubusercontent.com/samber/awesome-prometheus-alerts/$AWESOME/dist/rules/$p.yml" \
      -o "rules/upstream/awesome-$(dirname $p)-$(basename $p).yml"
  done
fi
rm -rf "$T"
"$BIN/prometheus" --version | head -1
