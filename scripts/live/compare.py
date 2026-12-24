"""Live check, step 3: compare what the real Prometheus + Alertmanager did in the live window
with what the offline pipeline (range queries + ported state machine + ported Alertmanager)
predicts for the same window.

The offline side starts from empty state at the window start, like the freshly started live
Prometheus (no ALERTS_FOR_STATE to restore). SLO ticket alerts read 1d and 3d recordings that the
live instance has no history for, so both sides drop them.

usage: python3 scripts/live/compare.py [--live $AF_DIR/live] [--out results/live-check.json]
"""
import argparse, gzip, json, os, sys, urllib.parse, urllib.request
from collections import defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from importlib import import_module

import yaml

A = import_module("50_alerts")
M = import_module("60_alertmanager")
from sim.scenario import STEP
import paths

ap = argparse.ArgumentParser()
ap.add_argument("--live", default=paths.LIVE)
ap.add_argument("--out", default="results/live-check.json")
ap.add_argument("--tolerance", type=int, default=90, help="seconds")
args = ap.parse_args()
L = args.live
meta = json.load(open(f"{L}/live.json"))
W, k0, t0 = meta["W"], meta["k0"], meta["t0"]
hours = int(os.environ.get("HOURS", 2))
k1 = k0 + hours * 120
END = W + hours * 3600
ports = {}
for line in open(f"{L}/ports"):
    c, pp, apo = line.split()
    ports[c] = int(pp.split("=")[1])
root = os.path.join(os.path.dirname(__file__), "..", "..")
SKIP = lambda lab: lab["alertname"] in ("Watchdog", "InfoInhibitor") or (lab["alertname"].endswith("BudgetBurn") and lab.get("severity") == "warning")
fp = lambda lab: tuple(sorted(lab.items()))
live_notes_all = [json.loads(x) for x in open(f"{L}/notifications.jsonl")] if os.path.exists(f"{L}/notifications.jsonl") else []
report = dict(window=dict(start=W, end=END, seed=meta["seed"], k0=k0), tolerance_s=args.tolerance, configs={})

for c in meta["configs"].split():
    cfg = A.load_config(c)
    ov = cfg.get("overrides", {})
    # ---- offline episodes for the window
    index = json.load(open(f"{L}/offline/vectors/index.json"))
    off = []
    import fnmatch
    for m in index:
        if not any(fnmatch.fnmatch(m["file"], p) for p in cfg["rules"]) or m.get("skipped") or m["alert"] in ov.get("drop", []):
            continue
        data = json.load(gzip.open(f"{L}/offline/vectors/{m['id']}.json.gz", "rt"))
        exempt = any(fnmatch.fnmatch(m["file"], p) for p in ov.get("exempt", []))
        f = A.steps(m["for_"]) if exempt else max(A.steps(m["for_"]), A.steps(ov.get("min_for", 0)))
        k = A.steps(m["keep_firing_for"]) if exempt else max(A.steps(m["keep_firing_for"]), A.steps(ov.get("keep_firing_for", 0)))
        rl = dict(m["labels"])
        if "page_only" in ov and rl.get("severity") == "critical" and m["alert"] not in ov["page_only"]:
            rl["severity"] = "warning"
        for s in data["series"]:
            runs = [[max(a, k0), min(b, k1)] for a, b in s["runs"] if b > k0 and a < k1]
            lab = dict(s["labels"]); lab.update(rl); lab["alertname"] = m["alert"]
            if SKIP(lab):
                continue
            for act, fired, res in A.episodes(runs, f, k, k1):
                off.append(dict(labels=lab, active=t0 + act * STEP, fired=t0 + fired * STEP, resolved=None if res is None else t0 + res * STEP))
    am = yaml.safe_load(open(os.path.join(root, cfg["alertmanager"])))
    off_notes = [n for n in M.simulate(off, am, END) if n["t"] < END]
    # ---- live episodes from ALERTS
    q = urllib.parse.urlencode(dict(query='ALERTS{alertstate="firing"}', start=W, end=END, step=STEP)).encode()
    res = json.load(urllib.request.urlopen(f"http://127.0.0.1:{ports[c]}/api/v1/query_range", data=q))["data"]["result"]
    live = []
    for s in res:
        lab = {a: b for a, b in s["metric"].items() if a not in ("__name__", "alertstate")}
        if SKIP(lab):
            continue
        ts = [float(t) for t, _ in s["values"]]
        start = prev = ts[0]
        for t in ts[1:] + [None]:
            if t is None or t - prev > STEP * 1.5:
                live.append(dict(labels=lab, fired=start, resolved=None if prev >= END - STEP else prev + STEP))
                if t is not None:
                    start = t
            if t is not None:
                prev = t
    # ---- match episodes
    by = defaultdict(list)
    for e in live:
        by[fp(e["labels"])].append(e)
    diffs, matched, off_only = [], 0, []
    used = set()
    for e in off:
        cands = [x for x in by.get(fp(e["labels"]), []) if id(x) not in used and abs(x["fired"] - e["fired"]) <= args.tolerance]
        if cands:
            x = min(cands, key=lambda x: abs(x["fired"] - e["fired"]))
            used.add(id(x))
            matched += 1
            diffs.append(x["fired"] - e["fired"])
        else:
            off_only.append(e)
    live_only = [x for x in live if id(x) not in used]
    # ---- match notifications
    ln = []
    for n in live_notes_all:
        parts = n["path"].strip("/").split("/")
        if parts[0] != c:
            continue
        pl = n["payload"]
        firing = sorted(fp(a["labels"]) for a in pl["alerts"] if a["status"] == "firing")
        ln.append(dict(t=n["t"], receiver=parts[1], firing=firing, group=pl.get("groupLabels", {})))
    on = [dict(t=n["t"], receiver=n["receiver"], firing=sorted(fp(x) for x in n["firing"]), group=dict(n["group"])) for n in off_notes]
    used, nm, n_diffs, on_only = set(), 0, [], []
    for n in on:
        cands = [x for x in ln if id(x) not in used and x["receiver"] == n["receiver"] and x["firing"] == n["firing"] and abs(x["t"] - n["t"]) <= args.tolerance]
        if cands:
            x = min(cands, key=lambda x: abs(x["t"] - n["t"]))
            used.add(id(x)); nm += 1; n_diffs.append(x["t"] - n["t"])
        else:
            on_only.append(n)
    ln_only = [x for x in ln if id(x) not in used]
    short = lambda e: dict(alertname=e["labels"]["alertname"], fired=e["fired"] - W, labels={k: v for k, v in e["labels"].items() if k in ("pod", "instance", "node", "deployment", "slo", "severity", "namespace")})
    nshort = lambda n: dict(t=round(n["t"] - W), receiver=n["receiver"], alerts=[dict(x)["alertname"] for x in n["firing"]])
    report["configs"][c] = dict(
        episodes_offline=len(off), episodes_live=len(live), episodes_matched=matched,
        fired_diff_s=dict(min=min(diffs, default=None), max=max(diffs, default=None),
                          median=sorted(diffs)[len(diffs) // 2] if diffs else None),
        offline_only=[short(e) for e in off_only], live_only=[short(e) for e in live_only],
        notifications_offline=len(on), notifications_live=len(ln), notifications_matched=nm,
        notification_diff_s=dict(min=min(n_diffs, default=None), max=max(n_diffs, default=None)),
        notifications_offline_only=[nshort(n) for n in on_only], notifications_live_only=[nshort(n) for n in ln_only])
    r = report["configs"][c]
    print(f"{c}: episodes {matched}/{len(off)} offline matched live ({len(live)} live); "
          f"notifications {nm}/{len(on)} matched ({len(ln)} live)")
os.makedirs(os.path.dirname(args.out), exist_ok=True)
json.dump(report, open(args.out, "w"), indent=1)
