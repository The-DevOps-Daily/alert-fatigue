"""Stage 3: backfill the recording rules the alerts read, on the same 30-second grid as the data.

`promtool tsdb create-blocks-from rules` evaluates each group at a hash-based offset inside the
interval, so its samples land between our grid points; with a 20 s lookback an alert query on the
grid could then miss them. We evaluate each recording rule with a range query on the grid
instead (what promtool does, without the offset), write the result as OpenMetrics and backfill
it with promtool, one dependency layer at a time.

usage: python3 scripts/30_record.py --work $WORK/seed-1
"""
import argparse, json, os, shutil, subprocess, sys, time, urllib.parse, urllib.request

import yaml

sys.path.insert(0, os.path.dirname(__file__))
from sim.scenario import N_STEPS, STEP

ap = argparse.ArgumentParser()
ap.add_argument("--work", required=True)
ap.add_argument("--bin", default=os.environ.get("BIN", "/dev/shm/af/bin"))
ap.add_argument("--port", type=int, default=int(os.environ.get("PROM_PORT", 19090)))
args = ap.parse_args()
root = os.path.join(os.path.dirname(__file__), "..")
W = args.work
t0 = json.load(open(f"{W}/meta.json"))["t0"]
LAYERS = [["rules/derived/kps-recording.yaml", "rules/slo/slo-recording-1.yaml"], ["rules/slo/slo-recording-2.yaml"]]
URL = f"http://127.0.0.1:{args.port}"


def ready():
    try:
        return urllib.request.urlopen(f"{URL}/-/ready", timeout=2).status == 200
    except Exception:
        return False


def start_prom():
    if ready():
        sys.exit(f"port {args.port} already serves a Prometheus; refusing to query the wrong TSDB")
    log = open(f"{W}/prometheus.log", "a")
    p = subprocess.Popen([f"{args.bin}/prometheus", f"--config.file={root}/config/prometheus-offline.yml", f"--storage.tsdb.path={W}/tsdb",
                          "--storage.tsdb.retention.time=100y", "--query.lookback-delta=20s", "--query.max-samples=200000000",
                          f"--web.listen-address=127.0.0.1:{args.port}", "--log.level=warn"], stdout=log, stderr=log)
    for _ in range(600):
        if p.poll() is not None:
            sys.exit("prometheus exited")
        if ready():
            return p
        time.sleep(1)
    p.terminate()
    sys.exit("prometheus did not become ready")


def query_range(expr, start, end):
    data = urllib.parse.urlencode(dict(query=expr, start=start, end=end, step=STEP)).encode()
    body = json.load(urllib.request.urlopen(f"{URL}/api/v1/query_range", data=data, timeout=900))
    if body.get("status") != "success":
        raise RuntimeError(body)
    return body["data"]["result"]


for n, layer in enumerate(LAYERS):
    prom = start_prom()
    try:
        series = {}  # (name, labels tuple) -> {ts: value}
        for path in layer:
            for g in yaml.safe_load(open(os.path.join(root, path)))["groups"]:
                for r in g["rules"]:
                    t = time.time()
                    for lo in range(0, N_STEPS, 2880):
                        hi = min(N_STEPS, lo + 2880) - 1
                        for s in query_range(r["expr"], t0 + lo * STEP, t0 + hi * STEP):
                            lab = {k: v for k, v in s["metric"].items() if k != "__name__"}
                            lab.update(r.get("labels", {}))
                            key = (r["record"], tuple(sorted(lab.items())))
                            series.setdefault(key, {}).update({int(float(ts)): v for ts, v in s["values"]})
                    print(f"  {r['record']} {dict(r.get('labels', {}))}: {time.time() - t:.0f}s", flush=True)
    finally:
        prom.terminate()
        prom.wait()
    om = f"{W}/recorded-{n}.om"
    with open(om, "w") as f:
        for (name, labels) in sorted(series, key=lambda k: k[0]):
            lab = ",".join(f'{k}="{v}"' for k, v in labels)
            pts = series[(name, labels)]
            f.write("".join(f"{name}{{{lab}}} {v} {ts}\n" for ts, v in sorted(pts.items())))
        f.write("# EOF\n")
    for attempt in range(4):
        while shutil.disk_usage(W).free < 650 * 2 ** 20:
            time.sleep(10)
        tmp = f"{W}/rec-{n}"
        shutil.rmtree(tmp, ignore_errors=True)
        r = subprocess.run([f"{args.bin}/promtool", "tsdb", "create-blocks-from", "openmetrics", "--max-block-duration=240h", om, tmp],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if r.returncode == 0:
            break
        print(f"promtool failed (attempt {attempt + 1}): {r.stderr.strip()[-200:]}", flush=True)
        time.sleep(30)
    else:
        sys.exit(1)
    for b in os.listdir(tmp):
        shutil.move(f"{tmp}/{b}", f"{W}/tsdb/{b}")
    shutil.rmtree(tmp)
    os.remove(om)
    print(f"recorded layer {n}: {len(series)} series", flush=True)
