"""Peak SLI error ratios during each user-facing outage, next to the burn-rate thresholds.

Needs Prometheus running on the seed's TSDB (scripts/lib.sh prom_start). Writes results/seed-N/sli-peaks.json.
usage: PROM_PORT=19095 bash -c '. scripts/lib.sh; prom_start $WORK/seed-3/tsdb; python3 scripts/85_sli_peaks.py --seed 3; prom_stop'
"""
import argparse, json, os, urllib.parse, urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--seed", type=int, required=True)
ap.add_argument("--url", default=f"http://127.0.0.1:{os.environ.get('PROM_PORT', '19090')}")
args = ap.parse_args()
root = os.path.join(os.path.dirname(__file__), "..")
truth = json.load(open(f"{root}/results/seed-{args.seed}/ground-truth.json"))
OBJ = {"checkout-availability": 0.005, "checkout-latency": 0.01}
out = {}
for ev in truth["events"]:
    if ev["kind"] not in ("outage_a", "outage_b"):
        continue
    r = out[ev["kind"]] = dict(minutes=round((ev["end"] - ev["start"]) / 60, 1))
    for slo, budget in OBJ.items():
        for w in ["5m", "30m", "1h", "6h"]:
            q = f'slo:sli_error:ratio_rate{w}{{slo="{slo}"}}'
            data = urllib.parse.urlencode(dict(query=q, start=ev["start"] - 600, end=ev["end"] + 3600, step=30)).encode()
            res = json.load(urllib.request.urlopen(f"{args.url}/api/v1/query_range", data=data))["data"]["result"]
            r[f"{slo}_{w}_max"] = round(max(float(v) for _, v in res[0]["values"]), 4) if res else None
        r[f"{slo}_page_threshold_1h"] = round(14.4 * budget, 4)
        r[f"{slo}_page_threshold_6h"] = round(6 * budget, 4)
    # how long users actually saw errors: 1-minute error ratio above 1% (checkout availability)
    q = ('sum(increase(http_requests_total{job="frontend",handler="/checkout",code=~"5.."}[1m]))'
         ' / sum(increase(http_requests_total{job="frontend",handler="/checkout"}[1m]))')
    data = urllib.parse.urlencode(dict(query=q, start=ev["start"], end=ev["end"] + 600, step=30)).encode()
    vals = [float(v) for _, v in json.load(urllib.request.urlopen(f"{args.url}/api/v1/query_range", data=data))["data"]["result"][0]["values"]]
    r["checkout-availability_1m_max"] = round(max(vals), 4)
    r["minutes_1m_error_ratio_over_1pct"] = sum(v > 0.01 for v in vals) * 30 / 60
json.dump(out, open(f"{root}/results/seed-{args.seed}/sli-peaks.json", "w"), indent=1)
print(args.seed, json.dumps(out))
