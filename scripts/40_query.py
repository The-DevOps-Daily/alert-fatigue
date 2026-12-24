"""Stage 4: evaluate every alerting rule expression over the whole week with real Prometheus.

A range query at a 30-second step evaluates the expression exactly as the rule manager would
at those timestamps (same engine, same lookback; samples and evaluations share one grid).
For each rule we store, per output label set, the runs of steps where the expression
returned that series. The `for` / `keep_firing_for` state machine runs later, in Python, so
one query serves every configuration.

usage: python3 scripts/40_query.py --work $WORK/seed-1 rules/upstream/*.y*ml rules/slo/slo-alerts.yaml
"""
import argparse, gzip, hashlib, json, os, sys, time, urllib.parse, urllib.request

import yaml

sys.path.insert(0, os.path.dirname(__file__))
from sim.scenario import N_STEPS, STEP

ap = argparse.ArgumentParser()
ap.add_argument("--work", required=True)
ap.add_argument("--url", default="http://127.0.0.1:19090")
ap.add_argument("files", nargs="+")
args = ap.parse_args()

t0 = json.load(open(f"{args.work}/meta.json"))["t0"]
out_dir = f"{args.work}/vectors"
os.makedirs(out_dir, exist_ok=True)


def rule_id(path, group, rule):
    key = json.dumps([os.path.basename(path), group, rule["alert"], rule["expr"], rule.get("labels", {})], sort_keys=True)
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def query_range(expr, start, end):
    data = urllib.parse.urlencode(dict(query=expr, start=start, end=end, step=STEP)).encode()
    with urllib.request.urlopen(f"{args.url}/api/v1/query_range", data=data, timeout=600) as r:
        body = json.load(r)
    if body.get("status") != "success":
        raise RuntimeError(body)
    return body["data"]["result"]


index = []
CHUNK = 2880  # one day of steps, below the 11,000-points-per-series limit
clock = time.time()
for path in args.files:
    doc = yaml.safe_load(open(path))
    for g in doc["groups"]:
        for rule in g["rules"]:
            if "alert" not in rule:
                continue
            rid = rule_id(path, g["name"], rule)
            meta = dict(id=rid, file=os.path.basename(path), group=g["name"], alert=rule["alert"], expr=rule["expr"],
                        for_=rule.get("for", "0s"), keep_firing_for=rule.get("keep_firing_for", "0s"), labels=rule.get("labels", {}))
            index.append(meta)
            dst = f"{out_dir}/{rid}.json.gz"
            if os.path.exists(dst):
                continue
            if "ALERTS" in rule["expr"]:
                meta["skipped"] = "reads ALERTS"
                json.dump(dict(meta=meta, series=[]), gzip.open(dst, "wt"))
                continue
            series = {}
            q0 = time.time()
            for lo in range(0, N_STEPS, CHUNK):
                hi = min(N_STEPS, lo + CHUNK) - 1
                for s in query_range(rule["expr"], t0 + lo * STEP, t0 + hi * STEP):
                    lab = dict(s["metric"])
                    lab.pop("__name__", None)
                    key = json.dumps(sorted(lab.items()))
                    steps = series.setdefault(key, [])
                    for ts, _v in s["values"]:
                        steps.append(int(round((float(ts) - t0) / STEP)))
            runs = []
            for key, steps in series.items():
                steps.sort()
                rr = []
                for k in steps:
                    if rr and k == rr[-1][1]:
                        rr[-1][1] = k + 1
                    else:
                        rr.append([k, k + 1])
                runs.append(dict(labels=dict(json.loads(key)), runs=rr))
            json.dump(dict(meta=meta, series=runs), gzip.open(dst, "wt"))
            print(f"{rule['alert']:45s} {len(runs):4d} series  {time.time() - q0:6.1f}s", flush=True)
json.dump(index, open(f"{out_dir}/index.json", "w"), indent=0)
print(f"{len(index)} rules, {time.time() - clock:.0f}s")
