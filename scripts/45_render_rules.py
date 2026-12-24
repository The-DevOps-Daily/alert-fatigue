"""Write the rule files a configuration actually loads, with its overrides applied
(min `for`, `keep_firing_for`, severity changes, dropped alerts). Expressions are copied
unchanged. Used for the live check and as the files to copy into a real setup.

usage: python3 scripts/45_render_rules.py --config kps-slo --out rules/generated
"""
import argparse, copy, fnmatch, glob, os, sys

import yaml

sys.path.insert(0, os.path.dirname(__file__))
from importlib import import_module

a = import_module("50_alerts")

ap = argparse.ArgumentParser()
ap.add_argument("--config", required=True)
ap.add_argument("--out", default="rules/generated")
ap.add_argument("--with-recording", action="store_true", help="also copy the recording rules (for a live Prometheus)")
args = ap.parse_args()
root = os.path.join(os.path.dirname(__file__), "..")
cfg = a.load_config(args.config)
ov = cfg.get("overrides", {})
files = sorted(glob.glob(f"{root}/rules/upstream/*.y*ml")) + [f"{root}/rules/slo/slo-alerts.yaml"]
groups = []
for path in files:
    if not any(fnmatch.fnmatch(os.path.basename(path), p) for p in cfg["rules"]):
        continue
    for g in yaml.safe_load(open(path))["groups"]:
        g = copy.deepcopy(g)
        rules = []
        for r in g["rules"]:
            if "record" in r:
                if args.with_recording:
                    rules.append(r)
                continue
            if r["alert"] in ov.get("drop", []):
                continue
            if any(fnmatch.fnmatch(os.path.basename(path), p) for p in ov.get("exempt", [])):
                rules.append(r)
                continue
            if ov.get("min_for") and a.seconds(r.get("for", 0)) < a.seconds(ov["min_for"]):
                r["for"] = ov["min_for"]
            if ov.get("keep_firing_for") and a.seconds(r.get("keep_firing_for", 0)) < a.seconds(ov["keep_firing_for"]):
                r["keep_firing_for"] = ov["keep_firing_for"]
            if "page_only" in ov and r.get("labels", {}).get("severity") == "critical" and r["alert"] not in ov["page_only"]:
                r["labels"]["severity"] = "warning"
            rules.append(r)
        if rules:
            g["rules"] = rules
            groups.append(g)
if args.with_recording and any(fnmatch.fnmatch("slo-alerts.yaml", p) for p in cfg["rules"]):
    for f in ["slo-recording-1.yaml", "slo-recording-2.yaml"]:
        groups += yaml.safe_load(open(f"{root}/rules/slo/{f}"))["groups"]
os.makedirs(args.out, exist_ok=True)
out = f"{args.out}/{args.config}{'-live' if args.with_recording else ''}.rules.yaml"
yaml.safe_dump({"groups": groups}, open(out, "w"), sort_keys=False, width=1000)
print(out, sum(len(g["rules"]) for g in groups), "rules")
