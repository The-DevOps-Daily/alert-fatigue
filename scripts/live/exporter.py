"""Serve the simulated cluster live, at wall-clock time, for a real Prometheus to scrape.

Each simulated scrape target is one path on this server. Prometheus finds the targets through
file_sd files that this process rewrites as pods come and go, with the same target labels the
offline pipeline attaches. A failed scrape in the simulation is an HTTP 503 here, so Prometheus
writes up=0 and staleness markers itself. The samples come from window.pkl, written by
`10_generate.py --window K0 K1` from the same simulation as the backfilled history.

usage: python3 scripts/live/exporter.py --window $LIVE/offline/window.pkl --from-step K0 --to-step K1 --sd-dir DIR [--port 19600]
"""
import argparse, json, os, pickle, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STEP = 30
ap = argparse.ArgumentParser()
ap.add_argument("--window", required=True)
ap.add_argument("--from-step", type=int, required=True)
ap.add_argument("--to-step", type=int, required=True)
ap.add_argument("--sd-dir", required=True)
ap.add_argument("--port", type=int, default=19600)
args = ap.parse_args()
w = pickle.load(open(args.window, "rb"))
t0, K0, K1, keys, targets, series = w["t0"], w["k0"], w["k1"], w["keys"], w["targets"], w["series"]
idx = {k: i for i, k in enumerate(keys)}
print(f"ready: {len(keys)} targets, steps {K0}..{K1}", flush=True)


def step_now():
    return int((time.time() - t0) // STEP)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        k = step_now()
        try:
            tk = keys[int(self.path.rsplit("/", 1)[1])]
        except (ValueError, IndexError):
            self.send_response(404); self.end_headers(); return
        t = targets[tk]
        if not (K0 <= k < K1) or not t["present"][k - K0] or not t["ok"][k - K0]:
            self.send_response(503); self.end_headers(); return
        body = "".join(f"{line}{float(seg[k - K0])!r}\n" for line, seg in series[tk] if seg[k - K0] == seg[k - K0]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def sd_loop():
    last = None
    while True:
        k = step_now()
        if k != last and args.from_step <= k < args.to_step:
            files = {"plain": [], "honor": []}
            for tk in keys:
                t = targets[tk]
                if not t["present"][k - K0]:
                    continue
                lab = dict(t["labels"])
                lab["__metrics_path__"] = f"/t/{idx[tk]}"
                files["honor" if t["honor"] else "plain"].append({"targets": [f"127.0.0.1:{args.port}"], "labels": lab})
            for name, tg in files.items():
                tmp = f"{args.sd_dir}/{name}.json.tmp"
                json.dump(tg, open(tmp, "w"))
                os.replace(tmp, f"{args.sd_dir}/{name}.json")
            last = k
        time.sleep(1)


os.makedirs(args.sd_dir, exist_ok=True)
threading.Thread(target=sd_loop, daemon=True).start()
ThreadingHTTPServer(("127.0.0.1", args.port), H).serve_forever()
