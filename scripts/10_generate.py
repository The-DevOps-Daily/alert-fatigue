"""Stage 1: simulate one week and write OpenMetrics files (one per day) plus the ground truth.

usage: python3 scripts/10_generate.py --seed 1 --work $WORK/seed-1 [--t0 2026-12-05T00:00:00Z]
"""
import argparse, datetime as dt, gzip, json, os, shutil, subprocess, sys, time
import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from sim.cluster import Sim
from sim.series import Builder
from sim.scenario import DAY, N_STEPS, STEP, WARMUP_DAYS

ap = argparse.ArgumentParser()
ap.add_argument("--seed", type=int, required=True)
ap.add_argument("--work", required=True)
ap.add_argument("--t0", default="2026-12-05T00:00:00Z", help="start of the warm-up (the measured week starts 2 days later, a Monday)")
ap.add_argument("--results", default=None)
ap.add_argument("--truth-only", action="store_true", help="rewrite the ground truth without the OpenMetrics files")
ap.add_argument("--tsdb", default=None, help="backfill each chunk into this TSDB with promtool right away and delete it (saves space)")
ap.add_argument("--window", nargs=2, type=int, default=None, metavar=("K0", "K1"),
                help="also write the per-target samples of steps K0..K1 for scripts/live/exporter.py")
ap.add_argument("--promtool", default=os.environ.get("BIN", "/dev/shm/af/bin") + "/promtool")
args = ap.parse_args()

t0 = int(dt.datetime.fromisoformat(args.t0.replace("Z", "+00:00")).timestamp())
os.makedirs(f"{args.work}/om", exist_ok=True)
clock = time.time()
sim = Sim(args.seed, t0).run()
b = Builder(sim).build()
if args.window:
    import pickle
    k0, k1 = args.window[0] - 4, args.window[1] + 4
    keys = sorted(b.targets)
    per_target = {k: [] for k in keys}
    for name, labels, source, start, values in b.logical:
        lo, hi = max(k0, start), min(k1, start + len(values))
        if lo >= hi:
            continue
        lab = ",".join(f'{a}="{v}"' for a, v in sorted(labels.items()))
        seg = np.full(k1 - k0, np.nan)
        seg[lo - k0:hi - k0] = values[lo - start:hi - start]
        for tk in b.sources[source]:
            per_target[tk].append((f"{name}{{{lab}}} " if lab else f"{name} ", seg))
    targets = {k: dict(labels=t.labels, honor=t.honor, present=t.present[k0:k1], ok=t.ok[k0:k1]) for k, t in b.targets.items()}
    pickle.dump(dict(t0=t0, k0=k0, k1=k1, keys=keys, targets=targets, series=per_target), open(f"{args.work}/window.pkl", "wb"))
    del per_target
print(f"simulated: {len(sim.pods)} pods, {time.time() - clock:.0f}s", flush=True)

# OpenMetrics needs every metric family contiguous in a file. promtool memory-maps its input,
# so one file per 2 hours keeps each plain-text file near 100 MB. Series are materialized one
# chunk at a time to keep memory low.
CHUNK = 2 * 3600 // STEP
keys_seen = set()
n_samples = 0
for chunk in range(N_STEPS // CHUNK):
    lo, hi = chunk * CHUNK, (chunk + 1) * CHUNK
    part = b.materialize_range(lo, hi)
    keys_seen.update(part)
    for v in part.values():
        n_samples += int((~np.isnan(v)).sum())
    if args.truth_only:
        continue
    path = f"{args.work}/om/chunk-{chunk:03d}.om" + ("" if args.tsdb else ".gz")
    ts_all = t0 + np.arange(lo, hi) * STEP
    with (open(path, "w") if args.tsdb else gzip.open(path, "wt", compresslevel=3)) as f:
        for (name, labels) in sorted(part, key=lambda k: k[0]):
            seg = part[(name, labels)]
            ok = ~np.isnan(seg)
            lab = ",".join(f'{k}="{v}"' for k, v in labels)
            prefix = f"{name}{{{lab}}} " if lab else f"{name} "
            f.write("".join(f"{prefix}{v!r} {t}\n" for v, t in zip(seg[ok].tolist(), ts_all[ok].tolist())))
        f.write("# EOF\n")
    del part
    if args.tsdb:
        os.makedirs(args.tsdb, exist_ok=True)
        # promtool preallocates a 512 MiB chunk segment while it writes a block: wait for room, retry
        for attempt in range(3):
            while shutil.disk_usage(args.tsdb).free < 650 * 2 ** 20:
                time.sleep(10)
            r = subprocess.run([args.promtool, "tsdb", "create-blocks-from", "openmetrics", "--max-block-duration=2h", path, args.tsdb],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if r.returncode == 0:
                break
            print(f"promtool failed on chunk {chunk} (attempt {attempt + 1}): {r.stderr.strip()[-200:]}", flush=True)
            time.sleep(20)
        else:
            sys.exit(1)
        os.remove(path)
print(f"wrote {len(keys_seen)} series, {n_samples} samples, {time.time() - clock:.0f}s", flush=True)
series = keys_seen

res = args.results or f"results/seed-{args.seed}"
os.makedirs(res, exist_ok=True)
week_start = t0 + WARMUP_DAYS * DAY * STEP
truth = dict(seed=args.seed, t0=t0, week_start=week_start, week_end=week_start + 7 * DAY * STEP, step=STEP,
             scenario={k: v for k, v in sim.sc.items()}, events=sim.events,
             evictions=[dict(e, ts=t0 + e["step"] * STEP) for e in sim.evictions],
             series=len(series), samples=n_samples, pods=len(sim.pods))
json.dump(truth, open(f"{res}/ground-truth.json", "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
json.dump(dict(t0=t0, seed=args.seed), open(f"{args.work}/meta.json", "w"))
