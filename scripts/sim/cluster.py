"""A small Kubernetes cluster simulated at 30-second steps.

It produces the series that node-exporter, kube-state-metrics, the kubelet (cAdvisor) and a
frontend service would expose, with the label sets the kube-prometheus-stack ServiceMonitors
attach. The simulator models what the alert rules look at: pod lifecycles (rollouts,
crash loops, evictions, drains, reboots), HPA scaling, CPU throttling, disk, memory,
conntrack, scrape failures and HTTP traffic. It does not model anything the rules cannot see.

Output: a list of series (name, labels, start step, float64 values with NaN = no sample) and
a ground-truth list of events.
"""
import hashlib
import math

import numpy as np

from .scenario import DAY, HOUR, MIN, N_STEPS, STEP, WARMUP_DAYS, build

GiB = 1024 ** 3
MiB = 1024 ** 2

PENDING, RUNNING, SUCCEEDED, FAILED = range(4)
PHASES = ["Pending", "Running", "Succeeded", "Failed", "Unknown"]
W_NONE, W_CREATING, W_CRASH, W_ERRPULL, W_BACKOFFPULL = range(5)
WAITING = [None, "ContainerCreating", "CrashLoopBackOff", "ErrImagePull", "ImagePullBackOff"]
T_NONE, T_ERROR, T_OOM, T_DONE = range(4)
TERMINATED = [None, "Error", "OOMKilled", "Completed"]
BACKOFF = [1, 1, 2, 3, 6, 10, 10]  # CrashLoopBackOff waits in steps: 10s, 20s, 40s, 80s, 160s, 300s

# name -> spec. cpu/mem in cores and bytes. mon=True pods run only on the monitoring node.
WORKLOADS = {
    "frontend": dict(ns="shop", kind="Deployment", replicas=2, cpu_req=0.25, cpu_lim=1.0, mem_req=256 * MiB, mem_lim=512 * MiB, mem=200 * MiB),
    "checkout": dict(ns="shop", kind="Deployment", replicas=3, cpu_req=0.5, cpu_lim=1.0, mem_req=512 * MiB, mem_lim=1 * GiB, mem=350 * MiB),
    "cart": dict(ns="shop", kind="Deployment", replicas=2, cpu_req=0.1, cpu_lim=0.2, mem_req=128 * MiB, mem_lim=256 * MiB, mem=110 * MiB),
    "catalog": dict(ns="shop", kind="Deployment", replicas=2, cpu_req=0.2, cpu_lim=0.5, mem_req=256 * MiB, mem_lim=512 * MiB, mem=220 * MiB),
    "payments-api": dict(ns="payments", kind="Deployment", replicas=2, cpu_req=0.3, cpu_lim=1.0, mem_req=512 * MiB, mem_lim=1 * GiB, mem=520 * MiB),
    "payments-db": dict(ns="payments", kind="StatefulSet", replicas=1, cpu_req=0.5, cpu_lim=2.0, mem_req=2 * GiB, mem_lim=4 * GiB, mem=2.2 * GiB),
    "coredns": dict(ns="kube-system", kind="Deployment", replicas=2, cpu_req=0.1, cpu_lim=None, mem_req=70 * MiB, mem_lim=170 * MiB, mem=45 * MiB),
    "kps-kube-state-metrics": dict(ns="monitoring", kind="Deployment", replicas=1, cpu_req=0.1, cpu_lim=None, mem_req=128 * MiB, mem_lim=256 * MiB, mem=150 * MiB, container="kube-state-metrics"),
    "prometheus-kps-kube-prometheus-stack-prometheus": dict(ns="monitoring", kind="StatefulSet", replicas=1, cpu_req=0.5, cpu_lim=None, mem_req=2 * GiB, mem_lim=None, mem=1.7 * GiB, container="prometheus", mon=True),
    "alertmanager-kps-kube-prometheus-stack-alertmanager": dict(ns="monitoring", kind="StatefulSet", replicas=1, cpu_req=0.05, cpu_lim=None, mem_req=64 * MiB, mem_lim=None, mem=60 * MiB, container="alertmanager", mon=True),
    "kps-kube-prometheus-stack-operator": dict(ns="monitoring", kind="Deployment", replicas=1, cpu_req=0.1, cpu_lim=0.2, mem_req=100 * MiB, mem_lim=200 * MiB, mem=60 * MiB, container="kube-prometheus-stack", mon=True),
    "kps-grafana": dict(ns="monitoring", kind="Deployment", replicas=1, cpu_req=0.1, cpu_lim=None, mem_req=128 * MiB, mem_lim=None, mem=180 * MiB, container="grafana", mon=True),
    "kps-prometheus-node-exporter": dict(ns="monitoring", kind="DaemonSet", cpu_req=0.1, cpu_lim=0.25, mem_req=30 * MiB, mem_lim=60 * MiB, mem=25 * MiB, container="node-exporter"),
    "kube-proxy": dict(ns="kube-system", kind="DaemonSet", cpu_req=0.1, cpu_lim=None, mem_req=50 * MiB, mem_lim=None, mem=35 * MiB),
}
JOB_SPEC = dict(ns="batch", kind="Job", cpu_req=1.0, cpu_lim=None, mem_req=1 * GiB, mem_lim=None, mem=900 * MiB, container="report")
EVICT_ORDER = ["catalog", "cart", "frontend", "payments-api", "coredns"]
PDB_MIN = {"checkout": 2, "frontend": 1, "payments-api": 1}
HPA = dict(name="checkout", min=3, max=6, rps_per_pod=9.0)
CHECKOUT_POD_CAPACITY = 25.0  # rps one ready checkout pod can serve
CATALOG_POD_CAPACITY = 200.0


def h(*parts, n=10, alphabet="bcdfghjklmnpqrstvwxz2456789"):
    d = hashlib.sha256("/".join(map(str, parts)).encode()).digest()
    return "".join(alphabet[b % len(alphabet)] for b in d[:n])


def uid(*parts):
    x = hashlib.sha256("/".join(map(str, parts)).encode()).hexdigest()
    return f"{x[:8]}-{x[8:12]}-{x[12:16]}-{x[16:20]}-{x[20:32]}"


class Node:
    def __init__(self, idx, name, ip, mon=False):
        self.idx, self.name, self.ip, self.mon = idx, name, ip, mon
        self.cpus, self.mem, self.disk = 4, 16 * GiB, 100 * GiB
        self.kernel = "6.8.0-49-generic"
        self.ready = True  # Ready condition true; False = unknown (kubelet not posting)
        self.down = False  # host rebooting: no exporter, no kubelet
        self.unschedulable = False
        self.disk_pressure = False
        self.boot_time = None
        self.rec = []  # per step: (ready, unsched, disk_pressure, down, kernel)


class Pod:
    def __init__(self, name, app, spec, owner_kind, owner_name, node, step, version, behavior=None):
        self.name, self.app, self.spec = name, app, spec
        self.ns = spec["ns"]
        self.container = spec.get("container", app)
        self.owner_kind, self.owner_name = owner_kind, owner_name
        self.node, self.created, self.version = node, step, version
        self.uid = uid(name, step)
        self.ip = None
        self.behavior = behavior or {}
        self.deleted = None
        self.stage = "pull" if self.behavior.get("pull_steps") else "creating"
        self.stage_left = self.behavior.get("pull_steps", 1)
        self.restarts = 0
        self.backoff_idx = 0
        self.run_steps = 0
        self.last_term = T_NONE
        self.evicted = False
        self.rec = []  # per step: (phase, ready, waiting, running, restarts, last_term, evicted)
        self.cpu, self.mem, self.thr = [], [], []
        self.leak = 0.0

    @property
    def ready(self):
        return self.stage == "running" and not self.node.down and self.node.ready

    @property
    def running(self):
        return self.stage in ("starting", "running") and not self.node.down

    def phase(self):
        if self.stage in ("pull", "creating"):
            return PENDING
        if self.stage == "succeeded":
            return SUCCEEDED
        if self.stage in ("failed", "evicted"):
            return FAILED
        return RUNNING

    def waiting(self):
        if self.stage == "pull":
            return W_ERRPULL if (self.stage_left % 4) < 2 else W_BACKOFFPULL
        if self.stage == "creating":
            return W_CREATING
        if self.stage == "backoff":
            return W_CRASH
        return W_NONE

    def crash(self, reason=T_ERROR):
        self.restarts += 1
        self.last_term = reason
        self.stage = "backoff"
        self.stage_left = BACKOFF[min(self.backoff_idx, len(BACKOFF) - 1)]
        self.backoff_idx += 1
        self.run_steps = 0

    def advance(self):
        """One step of the container lifecycle (node-independent part)."""
        if self.stage in ("succeeded", "failed", "evicted"):
            return
        if self.node.down:
            return
        if self.stage in ("pull", "creating", "backoff"):
            self.stage_left -= 1
            if self.stage_left <= 0:
                self.stage = "starting"
            return
        if self.stage == "starting":
            self.stage = "running"
            self.run_steps = 0
            return
        if self.stage == "running":
            self.run_steps += 1
            ca = self.behavior.get("crash_after")
            if ca and self.run_steps >= ca:
                self.crash(self.behavior.get("crash_reason", T_ERROR))
            elif self.run_steps > 20:
                self.backoff_idx = 0  # kubelet resets the back-off after a healthy run
            dur = self.behavior.get("job_steps")
            if dur and self.run_steps >= dur:
                if self.behavior.get("job_fail"):
                    self.stage, self.last_term = "failed", T_ERROR
                else:
                    self.stage, self.last_term = "succeeded", T_DONE


class Sim:
    def __init__(self, seed, t0):
        self.seed, self.t0 = seed, t0
        self.sc = build(seed)
        self.rng = np.random.default_rng(seed + 1000)
        self.nodes = [Node(i, n, f"10.0.0.{11 + i}") for i, n in enumerate(["node-a", "node-b", "node-c"])]
        self.nodes.append(Node(3, "node-mon", "10.0.0.14", mon=True))
        for n in self.nodes:
            n.boot_time = n.initial_boot = t0 - float(self.rng.uniform(5, 20)) * 86400
        self.pods = []  # every pod ever created
        self.live = {}  # name -> Pod (not deleted)
        self.events = []
        self.deploy = {}
        self.ip_counter = {n.name: 10 for n in self.nodes}
        self.i = 0

    # ---------- helpers ----------
    def ts(self, i):
        return self.t0 + i * STEP

    def ev(self, kind, cls, start, end, objects, **extra):
        self.events.append(dict(kind=kind, cls=cls, start=self.ts(start), end=self.ts(end), objects=sorted(set(objects)), **extra))

    def schedulable(self, mon):
        out = [n for n in self.nodes if n.mon == mon and not n.unschedulable and n.ready and not n.down and not n.disk_pressure]
        return out

    def pick_node(self, mon=False):
        cands = self.schedulable(mon)
        if not cands:
            return None
        load = {n.name: 0 for n in cands}
        for p in self.live.values():
            if p.node.name in load and p.spec["kind"] != "DaemonSet" and p.stage not in ("succeeded", "failed", "evicted"):
                load[p.node.name] += 1
        lo = min(load.values())
        best = [n for n in cands if load[n.name] == lo]
        return best[int(self.rng.integers(0, len(best)))]

    def new_pod(self, name, app, spec, owner_kind, owner_name, node, version, behavior=None):
        p = Pod(name, app, spec, owner_kind, owner_name, node, self.i, version, behavior)
        self.ip_counter[node.name] += 1
        p.ip = f"10.244.{node.idx}.{self.ip_counter[node.name]}"
        self.pods.append(p)
        self.live[name] = p
        return p

    def delete_pod(self, p):
        if p.deleted is None:
            p.deleted = self.i
            self.live.pop(p.name, None)

    # ---------- controllers ----------
    def setup(self):
        for app, spec in WORKLOADS.items():
            if spec["kind"] == "Deployment":
                d = dict(app=app, spec=spec, replicas=spec["replicas"], version="v1", gen=1, rs={}, cur=None,
                         behavior={}, hpa_low=0)
                self.deploy[app] = d
                self.new_rs(d, "v1", {})
            elif spec["kind"] == "DaemonSet":
                for n in self.nodes:
                    self.ds_pod(app, spec, n)
            elif spec["kind"] == "StatefulSet":
                self.sts = getattr(self, "sts", {})
                self.sts[app] = None
        self.jobs = []  # dicts: name, pods, start, end, state
        self.cron_last_schedule = None
        self.cron_last_success = None
        self.sts_rev = {}
        # pods start already running before t0
        for d in self.deploy.values():
            for _ in range(d["replicas"]):
                self.deploy_pod(d, warm=True)
        for app in getattr(self, "sts", {}):
            self.sts_pod(app, warm=True)

    def new_rs(self, d, version, behavior):
        rsname = f"{d['app']}-{h(d['app'], version, len(d['rs']))}"
        d["rs"][rsname] = dict(name=rsname, version=version, behavior=behavior, created=self.i, pods=[])
        d["cur"] = rsname
        return rsname

    def deploy_pod(self, d, warm=False):
        rs = d["rs"][d["cur"]]
        node = self.pick_node(d["spec"].get("mon", False))
        if node is None:
            return None
        name = f"{rs['name']}-{h(rs['name'], self.i, len(self.pods), n=5)}"
        p = self.new_pod(name, d["app"], d["spec"], "ReplicaSet", rs["name"], node, rs["version"], dict(rs["behavior"]))
        if warm:
            p.stage, p.created = "running", -1
        rs["pods"].append(p)
        return p

    def ds_pod(self, app, spec, node):
        name = f"{app}-{h(app, node.name, n=5)}"
        p = self.new_pod(name, app, spec, "DaemonSet", app, node, "v1")
        p.stage, p.created = "running", -1
        return p

    def sts_pod(self, app, warm=False):
        spec = WORKLOADS[app]
        node = self.pick_node(spec.get("mon", False))
        if node is None:
            return
        p = self.new_pod(f"{app}-0", app, spec, "StatefulSet", app, node, "v1")
        if warm:
            p.stage, p.created = "running", -1
        self.sts[app] = p

    def start_rollout(self, app, kind, extra):
        d = self.deploy[app]
        d["gen"] += 1
        if kind == "rollback":
            d["version"] = d["good_version"]
            behavior = {}
        else:
            d["good_version"] = d["version"] if kind == "bad" else None
            d["version"] = f"v{d['gen']}"
            behavior = {}
            if kind == "bad":
                behavior = {"crash_after": extra["crash_after"], "err_rate": extra["err_rate"], "crash_reason": T_OOM}
                d["good_version"] = d["rs"][d["cur"]]["version"]
            if kind == "slow_pull":
                behavior = {"pull_steps": extra["pull_steps"], "pull_once": True}
        self.new_rs(d, d["version"], behavior)

    def reconcile_deployment(self, d):
        """Rolling update with maxSurge 1, maxUnavailable 0, as the Deployment controller does it:
        clean up unhealthy old pods first, scale old pods down only while the rest keep R available,
        and add one surge pod at a time."""
        cur = d["rs"][d["cur"]]
        live = lambda ps: [p for p in ps if p.deleted is None and p.stage not in ("evicted", "failed")]
        new = live(cur["pods"])
        old = [p for rs in d["rs"].values() if rs is not cur for p in live(rs["pods"])]
        R = d["replicas"]
        if old:
            new_unavail = sum(not p.ready for p in new)
            cleanup = len(new) + len(old) - R - new_unavail
            for p in [p for p in old if not p.ready][:max(0, cleanup)]:
                self.delete_pod(p)
                old.remove(p)
            ready_total = sum(p.ready for p in new + old)
            can_remove = ready_total - R
            for p in sorted(old, key=lambda p: p.ready):
                if can_remove <= 0:
                    break
                if p.ready:
                    can_remove -= 1
                self.delete_pod(p)
                old.remove(p)
                break  # one pod per step
            if len(new) < R and len(new) + len(old) < R + 1:
                p = self.deploy_pod(d)
                if p is not None and cur["behavior"].get("pull_once"):
                    cur["behavior"] = {}
        else:
            while len(new) < R:
                p = self.deploy_pod(d)
                if p is None:
                    break
                new.append(p)
                if cur["behavior"].get("pull_once"):
                    cur["behavior"] = {}
            if len(new) > R:
                for p in sorted(new, key=lambda p: (p.ready, -p.created))[: len(new) - R]:
                    self.delete_pod(p)

    def hpa(self, rps):
        d = self.deploy[HPA["name"]]
        raw = int(math.ceil(rps / HPA["rps_per_pod"]))
        desired = int(min(HPA["max"], max(HPA["min"], raw)))
        d["limited"] = raw > HPA["max"] or raw < HPA["min"]  # ScalingLimited: TooManyReplicas / TooFewReplicas
        if desired > d["replicas"]:
            d["replicas"], d["hpa_low"] = desired, 0
        elif desired < d["replicas"]:
            d["hpa_low"] += 1
            if d["hpa_low"] >= 10:  # 5-minute scale-down stabilisation window
                d["replicas"], d["hpa_low"] = desired, 0
        else:
            d["hpa_low"] = 0
        d["desired"] = d["replicas"]  # status.desiredReplicas is the stabilised recommendation

    # ---------- traffic ----------
    def traffic(self):
        sc = self.sc
        i = np.arange(N_STEPS)
        hour = (i % DAY) / HOUR
        day = i // DAY
        weekday = (day - WARMUP_DAYS) % 7
        shape = 0.18 + 0.82 * np.exp(-(((hour - 19.5) / 4.5) ** 2)) + 0.3 * np.exp(-(((hour - 11) / 3) ** 2))
        shape = np.minimum(shape, 1.05)
        shape *= np.where(weekday >= 5, 1.0 + 0.1 * np.exp(-(((hour - 20) / 3) ** 2)), 1.0)
        factor = np.array(sc["day_factor"])[day]
        noise = np.zeros(N_STEPS)
        e = self.rng.normal(0, 0.02, N_STEPS)
        for k in range(1, N_STEPS):
            noise[k] = 0.98 * noise[k - 1] + e[k]
        self.load_shape = shape
        return sc["base_checkout_rps"] * shape * factor * (1 + noise)

    # ---------- main loop ----------
    def run(self):
        sc = self.sc
        self.setup()
        rps = self.traffic()
        self.rps = rps
        deploys = {}
        for dp in sc["deploys"]:
            deploys.setdefault(dp["step"], []).append(dp)
        batch_at = {b["start"]: b for b in sc["batch"]}
        patch = self.patch_plan()
        fill = sc["disk_fill"]
        fill_node = self.nodes[fill["node"]]
        self.disk_used = {n.name: np.zeros(N_STEPS) for n in self.nodes}
        base_used = {n.name: float(self.rng.uniform(0.45, 0.55)) * n.disk for n in self.nodes}
        log_gb = 0.0
        gc_done = 0
        evicted_n = 0
        pressure_since = None
        self.batch_runs = []  # (node, start, end, params)
        self.evictions = []
        oom_step, ksm_step = sc["oom"], sc["ksm_restart"]
        self.ksm_fail = set()
        self.frontend_codes = []  # per step: (rps_checkout, err_502, err_503, rps_browse, err_browse, slow)
        self.node_extra = {n.name: dict(cpu=np.zeros(N_STEPS), iowait=np.zeros(N_STEPS), load=np.zeros(N_STEPS),
                                        io=np.zeros(N_STEPS), queue=np.zeros(N_STEPS), tmp=np.zeros(N_STEPS))
                           for n in self.nodes}
        cur_batch = None
        fail_job_cleanup = sc["failed_job_cleanup"]

        for i in range(N_STEPS):
            self.i = i
            # --- node events ---
            for action in patch.get(i, []):
                self.patch_action(action)
            # disk: logs from the disk-fill event
            if fill["start"] <= i < fill["fix"]:
                log_gb += fill["gb_per_h"] / HOUR
            elif i == fill["fix"]:
                log_gb = 0.0
                gc_done = 0
            for n in self.nodes:
                used = base_used[n.name] + (i / DAY) * 0.15 * GiB + self.node_extra[n.name]["tmp"][i - 1 if i else 0]
                if n is fill_node:
                    used += log_gb * GiB - gc_done * GiB
                self.disk_used[n.name][i] = used
                avail = n.disk * 0.95 - used
                if n is fill_node:
                    if avail < 0.10 * n.disk and not n.disk_pressure:
                        if gc_done == 0:
                            gc_done = sc["disk_fill"]["image_gc_gb"]  # kubelet image GC first
                            self.evictions.append(dict(step=i, kind="image_gc", node=n.name))
                        n.disk_pressure = True
                        pressure_since = i
                    elif avail >= 0.10 * n.disk and n.disk_pressure and i - pressure_since >= 10:
                        n.disk_pressure = False  # eviction-pressure-transition-period 5m
                    if n.disk_pressure and gc_done and avail < 0.10 * n.disk and evicted_n < 3 and (i - pressure_since) % 4 == 0 and i - pressure_since >= 4:
                        for app in EVICT_ORDER:
                            victims = [p for p in self.live.values() if p.node is n and p.app == app and p.stage not in ("evicted", "failed", "succeeded")]
                            if victims:
                                v = victims[0]
                                v.stage, v.evicted = "evicted", True
                                evicted_n += 1
                                self.evictions.append(dict(step=i, kind="evict", node=n.name, pod=v.name))
                                break
            if i == fill["fix"] + 2 * MIN:
                # the fix also deletes the evicted pods
                for p in list(self.live.values()):
                    if p.evicted:
                        self.delete_pod(p)
                evicted_n = 0

            # --- deploys ---
            for dp in deploys.get(i, []):
                extra = dict(sc["outage_a"]) if dp["kind"] == "bad" else dp
                self.start_rollout(dp["service"], dp["kind"], extra)
            # --- HPA ---
            self.hpa(rps[i])
            # --- one-off container kills ---
            if i == oom_step:
                ps = [p for p in self.live.values() if p.app == "payments-api" and p.ready]
                if ps:
                    ps[0].crash(T_OOM)
                    self.oom_pod = ps[0]
            if i == ksm_step:
                ps = [p for p in self.live.values() if p.app == "kps-kube-state-metrics" and p.ready]
                if ps:
                    ps[0].crash(T_OOM)
                    self.ksm_fail.update([i, i + 1])
                    self.ksm_pod = ps[0]
            # --- cron job ---
            if i in batch_at:
                cur_batch = self.start_job(batch_at[i])
            if cur_batch:
                cur_batch = self.reconcile_job(cur_batch)
            if i == fail_job_cleanup:
                for j in self.jobs:
                    if j["state"] == "failed" and not j.get("deleted"):
                        self.delete_job(j)
            # --- controllers ---
            for d in self.deploy.values():
                self.reconcile_deployment(d)
            for app, p in self.sts.items():
                if p is None or p.deleted is not None or p.evicted:
                    if p is not None and p.evicted:
                        self.delete_pod(p)
                    self.sts_pod(app)
            # --- pod lifecycle ---
            for p in list(self.live.values()):
                p.advance()
            # --- traffic and usage ---
            self.usage(i, rps[i])
            # --- record ---
            for n in self.nodes:
                n.rec.append((n.ready, n.unschedulable, n.disk_pressure, n.down, n.kernel))
            for d in self.deploy.values():
                d.setdefault("spec_hist", []).append(d["replicas"])
                d.setdefault("gen_hist", []).append(d["gen"])
                d.setdefault("cur_hist", []).append(d["cur"])
                d.setdefault("desired_hist", []).append(d.get("desired", d["replicas"]))
                d.setdefault("limited_hist", []).append(d.get("limited", False))
            for p in self.live.values():
                p.rec.append((i, p.phase(), p.ready, p.waiting(), p.running, p.restarts, p.last_term, p.evicted))

        self.collect_events()
        return self

    # ---------- patch night ----------
    def patch_plan(self):
        pt = self.sc["patch"]
        plan = {}
        t = pt["start"]
        self.patch_windows = []
        for k, idx in enumerate(pt["order"]):
            n = self.nodes[idx]
            plan.setdefault(t, []).append(("cordon", n))
            plan.setdefault(t + 1, []).append(("drain", n))
            reboot = t + 3 * MIN
            plan.setdefault(reboot, []).append(("down", n))
            up = reboot + pt["down"][k]
            plan.setdefault(reboot + 2, []).append(("notready", n))
            plan.setdefault(up, []).append(("up", n))
            plan.setdefault(up + 1, []).append(("ready", n))
            plan.setdefault(up + 1 + 2 * MIN, []).append(("uncordon", n))
            self.patch_windows.append((n, t, up + 1 + 2 * MIN))
            t = up + 1 + 2 * MIN + 10 * MIN
        return plan

    def patch_action(self, action):
        kind, n = action
        if kind == "cordon":
            n.unschedulable = True
        elif kind == "drain":
            for p in list(self.live.values()):
                if p.node is n and p.spec["kind"] != "DaemonSet" and p.stage not in ("succeeded", "failed", "evicted"):
                    app = p.app
                    others = [q for q in self.live.values() if q.app == app and q is not p and q.ready]
                    if app in PDB_MIN and len(others) < PDB_MIN[app]:
                        # PDB blocks: kubectl drain retries; we evict once replacements are ready
                        self.pending_drain = getattr(self, "pending_drain", []) + [p]
                        continue
                    self.delete_pod(p)
        elif kind == "down":
            for p in getattr(self, "pending_drain", []):
                self.delete_pod(p)
            self.pending_drain = []
            n.down = True
        elif kind == "notready":
            n.ready = False
        elif kind == "up":
            n.down = False
            n.boot_time = self.ts(self.i)
            n.kernel = "6.8.0-51-generic"
            for p in self.live.values():
                if p.node is n and p.stage in ("running", "starting"):
                    p.restarts += 1
                    p.stage = "starting"
        elif kind == "ready":
            n.ready = True
        elif kind == "uncordon":
            n.unschedulable = False

    # ---------- jobs ----------
    def start_job(self, b):
        name = f"nightly-report-{int(self.ts(self.i) // 60)}"
        self.cron_last_schedule = self.ts(self.i)
        j = dict(name=name, start=self.i, b=b, pods=[], state="active", attempts=0, deleted=False)
        self.jobs.append(j)
        self.job_pod(j)
        return j

    def job_pod(self, j):
        b = j["b"]
        node = self.pick_node(False)
        steps = b["dur"] if not b["fail"] else int(self.rng.integers(6, 13))
        p = self.new_pod(f"{j['name']}-{h(j['name'], j['attempts'], n=5)}", "nightly-report", JOB_SPEC, "Job", j["name"], node, "v1",
                         dict(job_steps=steps, job_fail=b["fail"]))
        p.cpu_demand = b["cpu"]
        j["pods"].append(p)
        j["attempts"] += 1
        self.batch_runs.append(dict(node=node.name, start=self.i, pod=p.name, job=j["name"], b=b))

    def reconcile_job(self, j):
        p = j["pods"][-1]
        if p.stage == "succeeded":
            j["state"], j["end"] = "succeeded", self.i
            self.cron_last_success = self.ts(self.i)
            self.batch_runs[-1]["end"] = self.i
            done = [x for x in self.jobs if x["state"] == "succeeded" and not x["deleted"]]
            for old in done[:-3]:  # successfulJobsHistoryLimit: 3
                self.delete_job(old)
            return None
        if p.stage == "failed":
            self.batch_runs[-1]["end"] = self.i
            if j["attempts"] >= 3:  # backoffLimit: 2
                j["state"], j["end"] = "failed", self.i
                return None
            j.setdefault("retry_at", self.i + j["attempts"])
            if self.i >= j["retry_at"]:
                del j["retry_at"]
                self.job_pod(j)
        return j

    def delete_job(self, j):
        j["deleted"] = self.i
        for p in j["pods"]:
            self.delete_pod(p)

    # ---------- usage ----------
    def usage(self, i, rps):
        sc = self.sc
        by_app = {}
        for p in self.live.values():
            by_app.setdefault(p.app, []).append(p)
        ready = lambda app: [p for p in by_app.get(app, []) if p.ready]
        n_checkout = len(ready("checkout"))
        n_catalog = len(ready("catalog"))
        n_front = max(1, len(ready("frontend")))
        b = sc["outage_b"]
        out_b = b["start"] <= i < b["end"]
        ramp = 1.0
        if out_b:
            ramp = min(1.0, (i - b["start"]) / (3 * MIN), (b["end"] - i) / (2 * MIN))
        unavail = max(0.0, 1.0 - n_checkout * CHECKOUT_POD_CAPACITY / max(rps, 1e-9))
        bad_share = sum(p.behavior.get("err_rate", 0.0) for p in ready("checkout")) / max(1, n_checkout)
        unavail = min(1.0, unavail + (1 - unavail) * bad_share)  # 500s from the bad release, counted with 502s
        err503 = b["err"] * ramp if out_b else 0.0
        slow = b["slow"] * ramp if out_b else 0.0
        browse = 6.0 * rps
        unavail_browse = max(0.0, 1.0 - n_catalog * CATALOG_POD_CAPACITY / max(browse, 1e-9))
        self.frontend_codes.append((rps, unavail, err503, browse, unavail_browse, slow, n_front))
        shape = self.load_shape[i]
        for p in self.live.values():
            app = p.app
            if not p.running:
                c = 0.0
            elif app == "frontend":
                c = 0.05 + 0.0012 * (rps + browse) / n_front
            elif app == "checkout":
                c = 0.03 + 0.01 * rps / max(1, n_checkout) * (0.4 if out_b else 1.0)
            elif app == "cart":
                c = (0.02 + 0.006 * 1.5 * rps / max(1, len(ready("cart")))) * sc["cart_demand"]
            elif app == "catalog":
                c = 0.04 + 0.0015 * browse / max(1, n_catalog)
            elif app == "payments-api":
                c = 0.05 + 0.02 * 0.3 * rps / 2 * (0.3 if out_b else 1.0)
            elif app == "payments-db":
                c = 0.1 + 0.005 * rps
            elif app == "nightly-report":
                c = getattr(p, "cpu_demand", 1.0)
            elif app == "prometheus-kps-kube-prometheus-stack-prometheus":
                c = 0.35
            else:
                c = 0.02
            c *= 1 + float(self.rng.normal(0, 0.04))
            c = max(c, 0.0)
            lim = p.spec["cpu_lim"]
            thr = 0.0
            if lim and p.running:
                r = c / lim
                thr = 0.9 * min(1.0, max(0.0, (r - 0.6) / 0.6)) ** 1.5
                c = min(c, lim)
            m = p.spec["mem"] * (1 + 0.05 * shape) if p.running else 0.0
            if app == "payments-api" and p.running:
                m += p.run_steps * 0.02 * MiB
            if p.behavior.get("crash_after") and p.running:
                m += p.run_steps / p.behavior["crash_after"] * 0.6 * GiB  # the leak that ends in an OOM kill
            p.cpu.append((i, c, thr, m))

    def impact_start(self, a, b):
        """First step where more than 5% of checkout requests fail or are slower than 1 s."""
        for i in range(a, b):
            rps, unavail, err503, _, _, slow, _ = self.frontend_codes[i]
            if unavail + err503 + slow > 0.05:
                return self.ts(i)
        return None

    # ---------- ground truth ----------
    def collect_events(self):
        sc = self.sc
        ts = self.ts
        nodes = {n.name: n for n in self.nodes}

        def node_objs(n):
            return [f"node={n.name}", f"instance={n.ip}:9100", f"instance={n.ip}:10250", f"instance={n.ip}:10249"]

        def pods_on(n, a, b):
            return [f"pod={p.name}" for p in self.pods if p.node is n and p.created <= b and (p.deleted is None or p.deleted >= a)]

        # outage A
        a = sc["outage_a"]
        bad = [p for p in self.pods if p.app == "checkout" and a["start"] <= p.created <= a["rollback"] + 10 * MIN]
        self.ev("outage_a", "incident", a["start"], a["rollback"] + 4 * MIN,
                ["deployment=checkout", "horizontalpodautoscaler=checkout", "job=frontend", "service=checkout",
                 "slo=checkout-availability", "slo=checkout-latency", "poddisruptionbudget=checkout"]
                + [f"pod={p.name}" for p in bad] + [f"replicaset={p.owner_name}" for p in bad],
                note="bad checkout release: 500s on part of checkout, leaks memory until OOM-killed, rolled back")
        self.events[-1]["impact_start"] = self.impact_start(a["start"], a["rollback"] + 10 * MIN)
        b = sc["outage_b"]
        self.ev("outage_b", "incident", b["start"], b["end"],
                ["job=frontend", "slo=checkout-availability", "slo=checkout-latency"],
                note="payment dependency degraded: 5xx and slow checkout, no pod or node signal")
        self.events[-1]["impact_start"] = self.impact_start(b["start"], b["end"])
        f = sc["disk_fill"]
        fn = self.nodes[f["node"]]
        evicted = [e["pod"] for e in self.evictions if e["kind"] == "evict"]
        self.ev("disk_fill", "incident", f["start"], f["fix"] + 10 * MIN,
                node_objs(fn) + [f"pod={x}" for x in evicted],
                note=f"debug logs fill / on {fn.name}; image GC, then evictions; fixed next morning")
        # patch night: one event per node
        for n, a0, a1 in self.patch_windows:
            moved = [f"pod={p.name}" for p in self.pods if p.created >= a0 and p.created <= a1 + 4 * MIN and p.node is not n and p.spec["kind"] != "DaemonSet"]
            self.ev("patch_reboot", "noise", a0, a1, node_objs(n) + pods_on(n, a0, a1) + moved
                    + ["job=node-exporter", "job=kubelet", "job=kube-proxy", "daemonset=kps-prometheus-node-exporter", "daemonset=kube-proxy"],
                    note=f"planned drain and reboot of {n.name}")
        # batch runs
        for r in self.batch_runs:
            n = nodes[r["node"]]
            end = r.get("end", r["start"] + r["b"]["dur"])
            objs = node_objs(n) + [f"pod={r['pod']}", f"job_name={r['job']}"]
            self.ev("nightly_batch", "noise", r["start"], end, objs, note="nightly report job: CPU, IO and temp files")
        for j in self.jobs:
            if j["state"] == "failed":
                end = j["deleted"] if j["deleted"] else N_STEPS - 1
                self.ev("job_failed", "ticket", j["start"], end,
                        [f"job_name={j['name']}", "cronjob=nightly-report"] + [f"pod={p.name}" for p in j["pods"]],
                        note="nightly report failed 3 times; failed job kept until someone deletes it")
        for bk in sc["backup"]:
            self.ev("db_backup", "noise", bk["start"], bk["start"] + 25 * MIN,
                    ["persistentvolumeclaim=data-payments-db-0"], note="nightly dump written to the database volume, then removed")
        # deploys
        for dp in sc["deploys"]:
            if dp["kind"] in ("bad", "rollback"):
                continue
            d = self.deploy[dp["service"]]
            pods = [p for p in self.pods if p.app == dp["service"] and dp["step"] <= p.created <= dp["step"] + 15 * MIN]
            self.ev("deploy", "noise", dp["step"], dp["step"] + 10 * MIN + dp.get("pull_steps", 0),
                    [f"deployment={dp['service']}"] + [f"pod={p.name}" for p in pods] + [f"replicaset={p.owner_name}" for p in pods],
                    note=f"routine rollout of {dp['service']}" + (" with a slow image pull" if dp["kind"] == "slow_pull" else ""))
        if hasattr(self, "oom_pod"):
            p = self.oom_pod
            self.ev("oom_kill", "ticket", sc["oom"], sc["oom"] + 5 * MIN, [f"pod={p.name}", f"node={p.node.name}", f"instance={p.node.ip}:9100"],
                    note="payments-api container OOM-killed once")
        if hasattr(self, "ksm_pod"):
            p = self.ksm_pod
            self.ev("ksm_restart", "noise", sc["ksm_restart"], sc["ksm_restart"] + 3 * MIN,
                    [f"pod={p.name}", "job=kube-state-metrics", f"instance={p.ip}:8080", f"node={p.node.name}", f"instance={p.node.ip}:9100"], note="kube-state-metrics OOM-killed; two failed scrapes")
        st = sc["steal"]
        n = self.nodes[st["node"]]
        self.ev("cpu_steal", "noise", st["start"], st["start"] + st["dur"], node_objs(n), note="noisy neighbour steals CPU")
