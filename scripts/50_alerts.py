"""Stage 5: turn expression results into alert episodes for one configuration.

This is a port of Prometheus' alerting-rule state machine (rules/alerting.go, Eval):
- a new label set becomes pending at the first evaluation that returns it;
- it fires at the first evaluation where ts - activeAt >= for (same evaluation when for is 0);
- a pending alert that is missing from one evaluation is dropped;
- a firing alert that is missing resolves at that evaluation, unless keep_firing_for is set,
  in which case it keeps firing until ts - keepFiringSince >= keep_firing_for.

usage: python3 scripts/50_alerts.py --work $WORK/seed-1 --config kps-stock
"""
import argparse, fnmatch, gzip, json, os, re, sys

import yaml

sys.path.insert(0, os.path.dirname(__file__))
from sim.scenario import STEP

DUR = re.compile(r"(\d+)(ms|s|m|h|d|w)")
UNIT = dict(ms=0.001, s=1, m=60, h=3600, d=86400, w=604800)


def seconds(d):
    if isinstance(d, (int, float)):
        return float(d)
    return sum(int(n) * UNIT[u] for n, u in DUR.findall(str(d)))


def steps(d):
    return int(-(-seconds(d) // STEP))  # ceil


def episodes(runs, for_steps, keep_steps, n_steps):
    """runs: sorted [a, b) presence runs. Returns [(active, fired, resolved_or_None)]."""
    out = []
    firing = None  # (active, fired) of the current firing alert
    for a, b in runs:
        if firing is not None:
            # the previous run ended at prev_b; keep_firing_for may bridge the gap
            if keep_steps > 0 and a <= prev_b + keep_steps:
                pass  # still firing: keep_firing_for bridged the gap
            else:
                out.append((firing[0], firing[1], prev_b + keep_steps))
                firing = None
        if firing is None:
            fire_at = a + for_steps
            if fire_at < b:
                firing = (a, fire_at)
        prev_b = b
    if firing is not None:
        end = prev_b + keep_steps
        out.append((firing[0], firing[1], end if end < n_steps else None))
    return out


def load_config(name):
    cfg = yaml.safe_load(open(os.path.join(os.path.dirname(__file__), "..", "configs.yaml")))["configs"][name]
    return cfg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = load_config(args.config)
    from sim.scenario import N_STEPS
    index = json.load(open(f"{args.work}/vectors/index.json"))
    t0 = json.load(open(f"{args.work}/meta.json"))["t0"]
    ov = cfg.get("overrides", {})
    min_for = steps(ov.get("min_for", 0))
    keep_all = steps(ov.get("keep_firing_for", 0))
    drop = set(ov.get("drop", []))
    out = []
    for meta in index:
        if not any(fnmatch.fnmatch(meta["file"], pat) for pat in cfg["rules"]):
            continue
        if meta["alert"] in drop or meta.get("skipped"):
            continue
        data = json.load(gzip.open(f"{args.work}/vectors/{meta['id']}.json.gz", "rt"))
        exempt = any(fnmatch.fnmatch(meta["file"], p) for p in ov.get("exempt", []))
        f = steps(meta["for_"]) if exempt else max(steps(meta["for_"]), min_for)
        k = steps(meta["keep_firing_for"]) if exempt else max(steps(meta["keep_firing_for"]), keep_all)
        rule_labels = dict(meta["labels"])
        if "page_only" in ov and rule_labels.get("severity") == "critical" and meta["alert"] not in ov["page_only"]:
            rule_labels["severity"] = "warning"
        for s in data["series"]:
            labels = dict(s["labels"])
            labels.update(rule_labels)
            labels["alertname"] = meta["alert"]
            for active, fired, resolved in episodes(s["runs"], f, k, N_STEPS):
                out.append(dict(rule=meta["id"], labels=labels, active=t0 + active * STEP, fired=t0 + fired * STEP,
                                resolved=None if resolved is None else t0 + resolved * STEP, for_s=f * STEP, keep_s=k * STEP))
    os.makedirs(f"{args.work}/out/{args.config}", exist_ok=True)
    json.dump(out, open(f"{args.work}/out/{args.config}/episodes.json", "w"))
    print(f"{args.config}: {len(out)} episodes")


if __name__ == "__main__":
    main()
