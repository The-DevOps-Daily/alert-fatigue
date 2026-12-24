"""Run stages 5-7 for every configuration in configs.yaml on one seed."""
import argparse, os, subprocess, sys

import yaml

ap = argparse.ArgumentParser()
ap.add_argument("--work", required=True)
ap.add_argument("--seed", required=True)
ap.add_argument("--only", nargs="*")
args = ap.parse_args()
root = os.path.join(os.path.dirname(__file__), "..")
for name in yaml.safe_load(open(os.path.join(root, "configs.yaml")))["configs"]:
    if args.only and name not in args.only:
        continue
    for script, extra in [("50_alerts.py", []), ("60_alertmanager.py", []),
                          ("70_score.py", ["--truth", f"results/seed-{args.seed}/ground-truth.json"])]:
        subprocess.run([sys.executable, os.path.join(root, "scripts", script), "--work", args.work, "--config", name] + extra, check=True,
                       stdout=subprocess.DEVNULL if script != "70_score.py" else None)
