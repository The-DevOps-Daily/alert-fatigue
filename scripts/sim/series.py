"""Turn a finished Sim into Prometheus series with kube-prometheus-stack target labels.

Every logical series has a source (node-exporter on node X, kube-state-metrics, the kubelet,
one frontend pod). Sources map to scrape targets over time. When a target is down or a scrape
fails, the series has no sample at that step and `up` is 0, which is what Prometheus stores.
"""
import numpy as np

from .cluster import (FAILED, GiB, MiB, PENDING, PHASES, RUNNING, SUCCEEDED, TERMINATED, WAITING, WORKLOADS,
                      HPA, PDB_MIN, h, uid)
from .scenario import DAY, HOUR, MIN, N_STEPS, STEP

N = N_STEPS
NAN = np.nan


class Target:
    def __init__(self, key, labels, honor=False):
        self.key, self.labels, self.honor = key, labels, honor
        self.present = np.zeros(N, bool)
        self.ok = np.zeros(N, bool)  # scrape succeeded


def cumsum_reset(incr, reset):
    """Counter from per-step increments, restarting from 0 where reset is True."""
    out = np.empty_like(incr)
    acc = 0.0
    for k in range(len(incr)):
        if reset[k]:
            acc = 0.0
        acc += incr[k]
        out[k] = acc
    return out


class Builder:
    def __init__(self, sim):
        self.sim = sim
        self.rng = np.random.default_rng(sim.seed + 2000)
        self.logical = []  # (name, labels, source, start, values)
        self.targets = {}  # key -> Target
        self.sources = {}  # source -> [target keys]
        self.conntrack = {}

    def add(self, name, labels, source, start, values):
        values = np.asarray(values, dtype=np.float64)
        self.logical.append((name, labels, source, int(start), values))

    def full(self, name, labels, source, values):
        self.add(name, labels, source, 0, values)

    def const(self, name, labels, source, start, end, v=1.0):
        self.add(name, labels, source, start, np.full(end - start, float(v)))

    # ------------------------------------------------------------------ targets
    def build_targets(self):
        sim, rng = self.sim, self.rng
        down = {n.name: np.array([r[3] for r in n.rec]) for n in sim.nodes}
        batch_mask = {n.name: np.zeros(N, bool) for n in sim.nodes}
        for r in sim.batch_runs:
            end = r.get("end", r["start"] + r["b"]["dur"])
            batch_mask[r["node"]][r["start"]:end] = True
        p_bg = sim.sc["scrape_fail_p"]

        def random_fail(extra=None):
            f = rng.random(N) < p_bg
            if extra is not None:
                f |= extra & (rng.random(N) < 0.02)
            return f

        for n in sim.nodes:
            base = dict(namespace="monitoring", service="kps-prometheus-node-exporter", endpoint="http-metrics", container="node-exporter")
            ne_pod = [p for p in sim.pods if p.app == "kps-prometheus-node-exporter" and p.node is n][0]
            t = Target(f"ne:{n.name}", dict(job="node-exporter", instance=f"{n.ip}:9100", pod=ne_pod.name, **base))
            t.present[:] = True
            t.ok = ~down[n.name] & ~random_fail(batch_mask[n.name])
            self.reg(t, f"ne:{n.name}")
            for path in ["/metrics", "/metrics/cadvisor", "/metrics/probes"]:
                t = Target(f"kubelet:{n.name}:{path}", dict(job="kubelet", instance=f"{n.ip}:10250", node=n.name, namespace="kube-system",
                                                            service="kps-kube-prometheus-stack-kubelet", endpoint="https-metrics", metrics_path=path), honor=True)
                t.present[:] = True
                t.ok = ~down[n.name] & ~random_fail(batch_mask[n.name] if path == "/metrics/cadvisor" else None)
                self.reg(t, f"kubelet:{n.name}:{path}")
            kp = [p for p in sim.pods if p.app == "kube-proxy" and p.node is n][0]
            t = Target(f"kube-proxy:{n.name}", dict(job="kube-proxy", instance=f"{n.ip}:10249", namespace="kube-system", pod=kp.name,
                                                   service="kps-kube-prometheus-stack-kube-proxy", endpoint="http-metrics"))
            t.present[:] = True
            t.ok = ~down[n.name] & ~random_fail()
            self.reg(t, f"kube-proxy:{n.name}")

        for job, inst, ns, svc, ep in [
            ("apiserver", "10.0.0.2:443", "default", "kubernetes", "https"),
            ("kube-scheduler", "10.0.0.2:10259", "kube-system", "kps-kube-prometheus-stack-kube-scheduler", "http-metrics"),
            ("kube-controller-manager", "10.0.0.2:10257", "kube-system", "kps-kube-prometheus-stack-kube-controller-manager", "http-metrics"),
            ("kube-etcd", "10.0.0.2:2381", "kube-system", "kps-kube-prometheus-stack-kube-etcd", "http-metrics"),
        ]:
            t = Target(f"static:{job}", dict(job=job, instance=inst, namespace=ns, service=svc, endpoint=ep))
            t.present[:] = True
            t.ok = ~random_fail()
            self.reg(t, f"static:{job}")

        # pod-backed targets
        pod_targets = {
            "kps-kube-state-metrics": [("kube-state-metrics", 8080, "kps-kube-state-metrics", "http", True, "ksm")],
            "coredns": [("coredns", 9153, "kps-kube-prometheus-stack-coredns", "http-metrics", False, None)],
            "prometheus-kps-kube-prometheus-stack-prometheus": [
                ("kps-kube-prometheus-stack-prometheus", 9090, "kps-kube-prometheus-stack-prometheus", "http-web", False, None),
                ("kps-kube-prometheus-stack-prometheus", 8080, "kps-kube-prometheus-stack-prometheus", "reloader-web", False, None)],
            "alertmanager-kps-kube-prometheus-stack-alertmanager": [
                ("kps-kube-prometheus-stack-alertmanager", 9093, "kps-kube-prometheus-stack-alertmanager", "http-web", False, None),
                ("kps-kube-prometheus-stack-alertmanager", 8080, "kps-kube-prometheus-stack-alertmanager", "reloader-web", False, None)],
            "kps-kube-prometheus-stack-operator": [("kps-kube-prometheus-stack-operator", 10250, "kps-kube-prometheus-stack-operator", "https", True, None)],
            "kps-grafana": [("kps-grafana", 3000, "kps-grafana", "http-web", True, None)],
            "frontend": [("frontend", 8080, "frontend", "http", False, "pod")],
        }
        self.ksm_targets = []
        for p in sim.pods:
            for job, port, svc, ep, honor, src in pod_targets.get(p.app, []):
                container = p.container if ep != "reloader-web" else "config-reloader"
                t = Target(f"pod:{p.name}:{p.uid}:{ep}", dict(job=job, instance=f"{p.ip}:{port}", namespace=p.ns, pod=p.name,
                                                              service=svc, endpoint=ep, container=container), honor=honor)
                for rec in p.rec:
                    i, phase, ready, waiting, running = rec[0], rec[1], rec[2], rec[3], rec[4]
                    if phase == RUNNING:
                        t.present[i] = True
                        t.ok[i] = running and not down[p.node.name][i]
                t.ok &= ~random_fail()
                if p.app == "kps-kube-state-metrics":
                    for k in sim.ksm_fail:
                        t.ok[k] = False
                    self.ksm_targets.append(t)
                    self.reg(t, "ksm")
                elif src == "pod":
                    self.reg(t, f"pod:{p.name}:{p.uid}")
                else:
                    self.reg(t, None)
        # Only one ksm pod serves at a time (kube-state-metrics is a single replica).

    def reg(self, t, source):
        self.targets[t.key] = t
        if source:
            self.sources.setdefault(source, []).append(t.key)

    # ------------------------------------------------------------------ helpers
    def node_aggregates(self):
        sim = self.sim
        agg = {n.name: dict(cpu=np.zeros(N), mem=np.zeros(N), pods=np.zeros(N), front=np.zeros(N)) for n in sim.nodes}
        rows = sim.frontend_codes
        for p in sim.pods:
            a = agg[p.node.name]
            for i, c, thr, m in p.cpu:
                a["cpu"][i] += c
                a["mem"][i] += m
                if c > 0:
                    a["pods"][i] += 1
                if p.app == "frontend" and c > 0:
                    rps, _, _, browse, _, _, nf = rows[i]
                    a["front"][i] += (rps + browse) / nf
        return agg

    def boot_resets(self, n):
        downs = np.array([r[3] for r in n.rec])
        reset = np.zeros(N, bool)
        reset[1:] = downs[:-1] & ~downs[1:]
        return reset, downs

    # ------------------------------------------------------------------ node-exporter
    def node_exporter(self):
        sim, rng = self.sim, self.rng
        agg = self.node_aggregates()
        sc = sim.sc
        t = np.arange(N)
        hour = (t % DAY) / HOUR
        ooms = {}
        if hasattr(sim, "oom_pod"):
            ooms.setdefault(sim.oom_pod.node.name, []).append(sc["oom"])
        if hasattr(sim, "ksm_pod"):
            ooms.setdefault(sim.ksm_pod.node.name, []).append(sc["ksm_restart"])
        for n in sim.nodes:
            src = f"ne:{n.name}"
            ex = sim.node_extra[n.name]
            for r in sim.batch_runs:
                if r["node"] != n.name:
                    continue
                b = r["b"]
                end = r.get("end", r["start"] + b["dur"])
                sl = slice(r["start"], end)
                ex["iowait"][sl] += b["iowait"]
                ex["load"][sl] += b["load_extra"]
                ex["io"][sl] += b["io_util"]
                ex["queue"][sl] += b["queue"]
                ramp = np.linspace(0, b["tmp_gb"], end - r["start"]) * GiB
                ex["tmp"][sl] += ramp
            reset, downs = self.boot_resets(n)
            alive = ~downs
            st = sc["steal"]
            steal = np.full(N, 0.002) + np.abs(rng.normal(0, 0.001, N))
            if st["node"] == n.idx:
                steal[st["start"]:st["start"] + st["dur"]] += st["pct"] / 100
            busy_cores = np.minimum(agg[n.name]["cpu"] + 0.25, n.cpus * 0.97)
            busy = busy_cores / n.cpus
            iow = 0.003 + ex["iowait"] * (0.6 + 0.4 * rng.random(N))
            modes = {}
            for c in range(n.cpus):
                jit = np.clip(busy * (1 + rng.normal(0, 0.08, N)), 0, 0.97)
                fr = dict(user=0.72 * jit, system=0.2 * jit, softirq=0.05 * jit, irq=0.01 * jit, nice=np.full(N, 0.001),
                          iowait=iow * (1 + rng.normal(0, 0.1, N)).clip(0.5, 1.5), steal=steal)
                tot = sum(fr.values())
                scale = np.where(tot > 0.995, 0.995 / tot, 1.0)
                for k in fr:
                    fr[k] = fr[k] * scale
                fr["idle"] = 1 - sum(fr.values())
                for mode, f in fr.items():
                    v = cumsum_reset(f * STEP * alive, reset)
                    self.full("node_cpu_seconds_total", dict(cpu=str(c), mode=mode), src, v)
            load1 = busy_cores * 1.05 + ex["load"] + np.abs(rng.normal(0, 0.15, N))
            self.full("node_load1", {}, src, load1)
            self.full("node_load5", {}, src, ema(load1, 10))
            self.full("node_load15", {}, src, ema(load1, 30))
            mem_used = agg[n.name]["mem"] + 1.3 * GiB
            cache = (3.5 + 1.5 * np.sin(t / DAY * 2 * np.pi)) * GiB
            avail = n.mem - mem_used - 0.3 * GiB
            self.full("node_memory_MemTotal_bytes", {}, src, np.full(N, float(n.mem)))
            self.full("node_memory_MemAvailable_bytes", {}, src, avail)
            self.full("node_memory_MemFree_bytes", {}, src, np.maximum(avail - cache, 0.2 * GiB))
            self.full("node_memory_Cached_bytes", {}, src, cache)
            self.full("node_memory_Buffers_bytes", {}, src, np.full(N, 0.2 * GiB))
            self.full("node_memory_SwapTotal_bytes", {}, src, np.zeros(N))
            self.full("node_memory_SwapFree_bytes", {}, src, np.zeros(N))
            pgmaj = (3 + 100 * (ex["io"] > 0)) * STEP * (1 + 0.3 * rng.random(N))
            self.full("node_vmstat_pgmajfault", {}, src, cumsum_reset(pgmaj * alive, reset))
            oomk = np.zeros(N)
            for k in ooms.get(n.name, []):
                oomk[k] = 1
            self.full("node_vmstat_oom_kill", {}, src, cumsum_reset(oomk, reset))
            used = sim.disk_used[n.name] + ex["tmp"]
            fsl = dict(device="/dev/vda1", fstype="ext4", mountpoint="/")
            self.full("node_filesystem_size_bytes", fsl, src, np.full(N, float(n.disk)))
            self.full("node_filesystem_free_bytes", fsl, src, n.disk - used)
            self.full("node_filesystem_avail_bytes", fsl, src, n.disk * 0.95 - used)
            self.full("node_filesystem_files", fsl, src, np.full(N, 6553600.0))
            self.full("node_filesystem_files_free", fsl, src, 6553600.0 - 480000 - used / GiB * 900)
            self.full("node_filesystem_readonly", fsl, src, np.zeros(N))
            self.full("node_filesystem_device_error", fsl, src, np.zeros(N))
            util = np.clip(0.04 + ex["io"] + np.abs(rng.normal(0, 0.01, N)), 0, 1)
            queue = 0.08 + ex["queue"] * (0.7 + 0.6 * rng.random(N))
            d = dict(device="vda")
            self.full("node_disk_io_time_seconds_total", d, src, cumsum_reset(util * STEP * alive, reset))
            self.full("node_disk_io_time_weighted_seconds_total", d, src, cumsum_reset(queue * STEP * alive, reset))
            reads = (20 + 300 * ex["io"]) * STEP
            writes = (40 + 600 * ex["io"]) * STEP
            self.full("node_disk_reads_completed_total", d, src, cumsum_reset(reads * alive, reset))
            self.full("node_disk_writes_completed_total", d, src, cumsum_reset(writes * alive, reset))
            self.full("node_disk_read_time_seconds_total", d, src, cumsum_reset(reads * (0.002 + 0.02 * ex["io"]) * alive, reset))
            self.full("node_disk_write_time_seconds_total", d, src, cumsum_reset(writes * (0.003 + 0.03 * ex["io"]) * alive, reset))
            front = agg[n.name]["front"]
            rx = (200e3 + 25e3 * front + 2e3 * agg[n.name]["cpu"] * 100) * STEP
            tx = rx * 1.4
            e = dict(device="eth0")
            self.full("node_network_receive_bytes_total", e, src, cumsum_reset(rx * alive, reset))
            self.full("node_network_transmit_bytes_total", e, src, cumsum_reset(tx * alive, reset))
            self.full("node_network_receive_packets_total", e, src, cumsum_reset(rx / 900 * alive, reset))
            self.full("node_network_transmit_packets_total", e, src, cumsum_reset(tx / 1100 * alive, reset))
            for k in ["receive_errs_total", "transmit_errs_total", "receive_drop_total", "transmit_drop_total"]:
                self.full(f"node_network_{k}", e, src, np.zeros(N))
            self.full("node_network_up", e, src, np.ones(N))
            # conntrack entries follow traffic smoothly: slow drift (AR(1), ~1%) plus a few hundred entries of jitter
            drift = np.zeros(N)
            e3 = rng.normal(0, 0.002, N)
            for k in range(1, N):
                drift[k] = 0.98 * drift[k - 1] + e3[k]
            ct = (2500 + 480 * front * sc["conntrack_factor"]) * (1 + drift) + rng.normal(0, 300, N)
            self.full("node_nf_conntrack_entries", {}, src, np.round(ct))
            self.conntrack[n.name] = ct / 131072.0
            self.full("node_nf_conntrack_entries_limit", {}, src, np.full(N, 131072.0))
            off = np.zeros(N)
            e2 = rng.normal(0, 0.0002, N)
            for k in range(1, N):
                off[k] = 0.95 * off[k - 1] + e2[k]
            self.full("node_timex_offset_seconds", {}, src, off)
            sync = np.ones(N)
            sync[np.roll(reset, 0)] = 0
            self.full("node_timex_sync_status", {}, src, sync)
            self.full("node_timex_maxerror_seconds", {}, src, np.where(sync == 0, 16.0, 0.004 + np.abs(off)))
            self.full("node_filefd_allocated", {}, src, 4000 + 180 * agg[n.name]["pods"])
            self.full("node_filefd_maximum", {}, src, np.full(N, 9.223372036854776e18))
            self.full("node_boot_time_seconds", {}, src, self.boot_series(n))
            self.full("node_time_seconds", {}, src, sim.t0 + t * float(STEP))
            cs = (2000 + 3500 * busy_cores) * STEP * (1 + rng.normal(0, 0.05, N))
            self.full("node_context_switches_total", {}, src, cumsum_reset(cs * alive, reset))
            self.full("node_textfile_scrape_error", {}, src, np.zeros(N))
            kern = np.array([r[4] for r in n.rec])
            for k in sorted(set(kern)):
                idx = np.where(kern == k)[0]
                self.add("node_uname_info", dict(machine="x86_64", nodename=n.name, release=k, sysname="Linux",
                                                 version="#51-Ubuntu SMP"), src, idx[0], np.ones(idx[-1] - idx[0] + 1))

    def boot_series(self, n):
        sim = self.sim
        reset, downs = self.boot_resets(n)
        out = np.empty(N)
        cur = n.initial_boot
        for k in range(N):
            if reset[k]:
                cur = sim.t0 + k * STEP - 40
            out[k] = cur
        return out

    # ------------------------------------------------------------------ kubelet + cadvisor
    def kubelet(self):
        sim, rng = self.sim, self.rng
        for n in sim.nodes:
            src = f"kubelet:{n.name}:/metrics"
            self.full("kubelet_node_name", dict(node=n.name), src, np.ones(N))
            running = np.zeros(N)
            for p in sim.pods:
                if p.node is n:
                    for rec in p.rec:
                        if rec[4]:
                            running[rec[0]] += 1
            self.full("kubelet_running_pods", {}, src, running)
            ev = [e for e in sim.evictions if e["kind"] == "evict" and e["node"] == n.name]
            if ev:
                inc = np.zeros(N)
                for e in ev:
                    inc[e["step"]] += 1
                first = ev[0]["step"]
                self.add("kubelet_evictions", dict(eviction_signal="nodefs.available"), src, first, np.cumsum(inc)[first:])
        # PVC volume stats come from the kubelet of the node that runs payments-db-0
        sc = sim.sc
        used = np.full(N, 28 * GiB) + np.arange(N) / DAY * 0.4 * GiB
        for bk in sc["backup"]:
            s = bk["start"]
            used[s:s + 10 * MIN] += np.linspace(0, bk["gb"], 10 * MIN) * GiB
            used[s + 10 * MIN:s + 25 * MIN] += bk["gb"] * GiB
        cap = 50 * GiB
        for p in sim.pods:
            if p.app != "payments-db":
                continue
            idx = np.array([r[0] for r in p.rec if r[4]])
            if len(idx) == 0:
                continue
            a, b = idx[0], idx[-1] + 1
            src = f"kubelet:{p.node.name}:/metrics"
            pl = dict(namespace="payments", persistentvolumeclaim="data-payments-db-0")
            self.add("kubelet_volume_stats_capacity_bytes", pl, src, a, np.full(b - a, float(cap)))
            self.add("kubelet_volume_stats_used_bytes", pl, src, a, used[a:b])
            self.add("kubelet_volume_stats_available_bytes", pl, src, a, cap - used[a:b])
            self.add("kubelet_volume_stats_inodes", pl, src, a, np.full(b - a, 3276800.0))
            self.add("kubelet_volume_stats_inodes_free", pl, src, a, np.full(b - a, 3270000.0))
            self.add("kubelet_volume_stats_inodes_used", pl, src, a, np.full(b - a, 6800.0))
        # cAdvisor
        for p in sim.pods:
            src = f"kubelet:{p.node.name}:/metrics/cadvisor"
            rows = [(i, c, thr, m) for i, c, thr, m in p.cpu]
            if not rows:
                continue
            recs = {r[0]: r for r in p.rec}
            idx = np.array([r[0] for r in rows])
            a, b = idx[0], idx[-1] + 1
            cpu = np.zeros(b - a)
            thr = np.zeros(b - a)
            mem = np.zeros(b - a)
            run = np.zeros(b - a, bool)
            restarts = np.zeros(b - a)
            for i, c, t_, m in rows:
                cpu[i - a], thr[i - a], mem[i - a] = c, t_, m
                r = recs.get(i)
                if r:
                    run[i - a] = r[4]
                    restarts[i - a] = r[5]
            reset = np.zeros(b - a, bool)
            reset[1:] = restarts[1:] != restarts[:-1]
            cid = h(p.uid, "c", n=12)
            image = f"registry.example.com/{p.ns}/{p.app}:{p.version}"
            lab = dict(container=p.container, id=f"/kubepods/burstable/pod{p.uid}/{cid}", image=image, name=cid, namespace=p.ns, pod=p.name)
            v = np.where(run, cumsum_reset(cpu * STEP, reset), NAN)
            self.add("container_cpu_usage_seconds_total", dict(lab, cpu="total"), src, a, v)
            self.add("container_memory_working_set_bytes", lab, src, a, np.where(run, mem, NAN))
            self.add("container_memory_rss", lab, src, a, np.where(run, mem * 0.8, NAN))
            self.add("container_memory_cache", lab, src, a, np.where(run, mem * 0.15, NAN))
            self.add("container_memory_swap", lab, src, a, np.where(run, 0.0, NAN))
            if p.spec["cpu_lim"]:
                per = np.full(b - a, 10.0 * STEP) * (cpu > 0.005)
                self.add("container_cpu_cfs_periods_total", lab, src, a, np.where(run, cumsum_reset(per, reset), NAN))
                self.add("container_cpu_cfs_throttled_periods_total", lab, src, a, np.where(run, cumsum_reset(per * thr, reset), NAN))

    # ------------------------------------------------------------------ kube-state-metrics
    def ksm(self):
        sim = self.sim
        S = "ksm"
        for n in sim.nodes:
            rec = n.rec
            ready = np.array([r[0] for r in rec], float)
            unsched = np.array([r[1] for r in rec], float)
            dp = np.array([r[2] for r in rec], float)
            kern = np.array([r[4] for r in rec])
            for k in sorted(set(kern)):
                idx = np.where(kern == k)[0]
                self.add("kube_node_info", dict(node=n.name, internal_ip=n.ip, kernel_version=k, os_image="Ubuntu 24.04.1 LTS",
                                                container_runtime_version="containerd://1.7.24", kubelet_version="v1.34.2",
                                                kubeproxy_version="v1.34.2", provider_id=f"digitalocean://{4000 + n.idx}"),
                         S, idx[0], np.ones(idx[-1] - idx[0] + 1))
            conds = dict(Ready=(ready, 1 - ready, np.zeros(N)), MemoryPressure=None, DiskPressure=None, PIDPressure=None, NetworkUnavailable=None)
            for c in conds:
                if c == "Ready":
                    t_, unk = ready, 1 - ready
                    f_ = np.zeros(N)
                elif c == "DiskPressure":
                    t_, f_, unk = dp * ready, (1 - dp) * ready, 1 - ready
                else:
                    t_, f_, unk = np.zeros(N), ready.copy(), 1 - ready
                self.full("kube_node_status_condition", dict(node=n.name, condition=c, status="true"), S, t_)
                self.full("kube_node_status_condition", dict(node=n.name, condition=c, status="false"), S, f_)
                self.full("kube_node_status_condition", dict(node=n.name, condition=c, status="unknown"), S, unk)
            self.full("kube_node_spec_unschedulable", dict(node=n.name), S, unsched)
            taints = []
            if n.mon:
                taints.append(("dedicated", "monitoring", "NoSchedule", np.ones(N, bool)))
            taints.append(("node.kubernetes.io/unschedulable", "", "NoSchedule", unsched > 0))
            taints.append(("node.kubernetes.io/unreachable", "", "NoSchedule", ready < 1))
            taints.append(("node.kubernetes.io/unreachable", "", "NoExecute", ready < 1))
            taints.append(("node.kubernetes.io/disk-pressure", "", "NoSchedule", dp > 0))
            for key, val, eff, mask in taints:
                for a, b in runs(mask):
                    self.const("kube_node_spec_taint", dict(node=n.name, key=key, value=val, effect=eff), S, a, b)
            for res, unit, cap, alloc in [("cpu", "core", 4, 3.92), ("memory", "byte", n.mem, n.mem - 1.1 * GiB), ("pods", "integer", 110, 110),
                                          ("ephemeral_storage", "byte", n.disk, n.disk * 0.9)]:
                self.full("kube_node_status_capacity", dict(node=n.name, resource=res, unit=unit), S, np.full(N, float(cap)))
                self.full("kube_node_status_allocatable", dict(node=n.name, resource=res, unit=unit), S, np.full(N, float(alloc)))

        for p in sim.pods:
            if not p.rec:
                continue
            a = p.rec[0][0]
            b = p.rec[-1][0] + 1
            L = b - a
            arr = lambda k: np.array([r[k] for r in p.rec], float)
            phase, ready, waiting, running, restarts, lterm, evicted = (arr(k) for k in range(1, 8))
            pl = dict(namespace=p.ns, pod=p.name, uid=p.uid)
            created_by_kind = p.owner_kind
            self.const("kube_pod_info", dict(pl, host_ip=p.node.ip, pod_ip=p.ip, node=p.node.name, created_by_kind=created_by_kind,
                                             created_by_name=p.owner_name, priority_class="", host_network="false"), S, a, b)
            self.const("kube_pod_owner", dict(pl, owner_kind=p.owner_kind, owner_name=p.owner_name, owner_is_controller="true"), S, a, b)
            self.const("kube_pod_created", pl, S, a, b, sim.ts(max(p.created, 0)) if p.created >= 0 else sim.t0 - 3 * 86400)
            for k, name in enumerate(PHASES):
                self.add("kube_pod_status_phase", dict(pl, phase=name), S, a, (phase == k).astype(float) if k < 4 else np.zeros(L))
            self.add("kube_pod_status_ready", dict(pl, condition="true"), S, a, ready)
            self.add("kube_pod_status_ready", dict(pl, condition="false"), S, a, 1 - ready)
            self.add("kube_pod_status_ready", dict(pl, condition="unknown"), S, a, np.zeros(L))
            self.add("kube_pod_status_reason", dict(pl, reason="Evicted"), S, a, evicted)
            sched = np.ones(L)
            self.add("kube_pod_status_scheduled", dict(pl, condition="true"), S, a, sched)
            cl = dict(pl, container=p.container)
            image = f"registry.example.com/{p.ns}/{p.app}:{p.version}"
            self.const("kube_pod_container_info", dict(cl, image=image, image_spec=image, image_id=f"{image}@sha256:{h(image, n=16)}",
                                                       container_id=f"containerd://{h(p.uid, 'c', n=12)}"), S, a, b)
            self.add("kube_pod_container_status_ready", cl, S, a, ready)
            self.add("kube_pod_container_status_running", cl, S, a, running)
            self.add("kube_pod_container_status_waiting", cl, S, a, (waiting > 0).astype(float))
            self.add("kube_pod_container_status_terminated", cl, S, a, (phase >= 2).astype(float))
            self.add("kube_pod_container_status_restarts_total", cl, S, a, restarts)
            for k, reason in enumerate(WAITING):
                if reason:
                    m = waiting == k
                    for s0, s1 in runs(m):
                        self.const("kube_pod_container_status_waiting_reason", dict(cl, reason=reason), S, a + s0, a + s1)
            for k, reason in enumerate(TERMINATED):
                if reason:
                    m = lterm == k
                    for s0, s1 in runs(m):
                        self.const("kube_pod_container_status_last_terminated_reason", dict(cl, reason=reason), S, a + s0, a + s1)
            sp = p.spec
            for res, unit, req, lim in [("cpu", "core", sp["cpu_req"], sp["cpu_lim"]), ("memory", "byte", sp["mem_req"], sp["mem_lim"])]:
                rl = dict(cl, node=p.node.name, resource=res, unit=unit)
                if req:
                    self.const("kube_pod_container_resource_requests", rl, S, a, b, req)
                if lim:
                    self.const("kube_pod_container_resource_limits", rl, S, a, b, lim)

        self.ksm_workloads()

    def ksm_workloads(self):
        sim = self.sim
        S = "ksm"
        pods_by_owner = {}
        for p in sim.pods:
            pods_by_owner.setdefault((p.owner_kind, p.owner_name), []).append(p)

        def counts(pods, pred):
            out = np.zeros(N)
            for p in pods:
                for r in p.rec:
                    if pred(r):
                        out[r[0]] += 1
            return out

        alive = lambda r: r[1] in (PENDING, RUNNING)
        rdy = lambda r: r[2]
        # Deployments and their ReplicaSets
        for app, d in sim.deploy.items():
            ns = d["spec"]["ns"]
            dl = dict(namespace=ns, deployment=app)
            rs_pods = {name: pods_by_owner.get(("ReplicaSet", name), []) for name in d["rs"]}
            allp = [p for ps in rs_pods.values() for p in ps]
            spec = np.array(d["spec_hist"], float)
            gen = np.array(d["gen_hist"], float)
            cur_rs = d["cur_hist"]
            avail = counts(allp, rdy)
            total = counts(allp, alive)
            updated = np.zeros(N)
            for name, ps in rs_pods.items():
                c = counts(ps, alive)
                mask = np.array([x == name for x in cur_rs])
                updated += np.where(mask, c, 0)
            self.full("kube_deployment_spec_replicas", dl, S, spec)
            self.full("kube_deployment_status_replicas", dl, S, total)
            self.full("kube_deployment_status_replicas_available", dl, S, avail)
            self.full("kube_deployment_status_replicas_ready", dl, S, avail)
            self.full("kube_deployment_status_replicas_unavailable", dl, S, np.maximum(spec - avail, 0))
            self.full("kube_deployment_status_replicas_updated", dl, S, updated)
            self.full("kube_deployment_metadata_generation", dl, S, gen)
            self.full("kube_deployment_status_observed_generation", dl, S, gen)
            av = (avail >= spec).astype(float)
            for cond, t_ in [("Available", av), ("Progressing", np.ones(N))]:
                self.full("kube_deployment_status_condition", dict(dl, condition=cond, status="true"), S, t_)
                self.full("kube_deployment_status_condition", dict(dl, condition=cond, status="false"), S, 1 - t_)
                self.full("kube_deployment_status_condition", dict(dl, condition=cond, status="unknown"), S, np.zeros(N))
            for name, rs in d["rs"].items():
                ps = rs_pods[name]
                a = max(rs["created"], 0)
                rl = dict(namespace=ns, replicaset=name)
                self.const("kube_replicaset_owner", dict(rl, owner_kind="Deployment", owner_name=app, owner_is_controller="true"), S, a, N)
                # the controller moves .spec.replicas one pod at a time, so it tracks the pods that exist
                self.add("kube_replicaset_spec_replicas", rl, S, a, counts(ps, alive)[a:])
                self.add("kube_replicaset_status_replicas", rl, S, a, counts(ps, alive)[a:])
                self.add("kube_replicaset_status_ready_replicas", rl, S, a, counts(ps, rdy)[a:])
        # StatefulSets
        for app in sim.sts:
            spec = WORKLOADS[app]
            ps = pods_by_owner.get(("StatefulSet", app), [])
            sl = dict(namespace=spec["ns"], statefulset=app)
            r_ = counts(ps, rdy)
            al = counts(ps, alive)
            rev = f"{app}-{h(app, 'rev', n=10)}"
            for nm, v in [("kube_statefulset_replicas", np.ones(N)), ("kube_statefulset_status_replicas", al),
                          ("kube_statefulset_status_replicas_ready", r_), ("kube_statefulset_status_replicas_available", r_),
                          ("kube_statefulset_status_replicas_current", al), ("kube_statefulset_status_replicas_updated", al),
                          ("kube_statefulset_metadata_generation", np.ones(N)), ("kube_statefulset_status_observed_generation", np.ones(N))]:
                self.full(nm, sl, S, v)
            self.full("kube_statefulset_status_current_revision", dict(sl, revision=rev), S, np.ones(N))
            self.full("kube_statefulset_status_update_revision", dict(sl, revision=rev), S, np.ones(N))
        # DaemonSets
        for app in ["kps-prometheus-node-exporter", "kube-proxy"]:
            spec = WORKLOADS[app]
            ps = pods_by_owner.get(("DaemonSet", app), [])
            dl = dict(namespace=spec["ns"], daemonset=app)
            r_ = counts(ps, rdy)
            nn = float(len(sim.nodes))
            for nm, v in [("kube_daemonset_status_desired_number_scheduled", np.full(N, nn)),
                          ("kube_daemonset_status_current_number_scheduled", np.full(N, nn)),
                          ("kube_daemonset_status_number_ready", r_), ("kube_daemonset_status_number_available", r_),
                          ("kube_daemonset_status_number_unavailable", nn - r_), ("kube_daemonset_status_number_misscheduled", np.zeros(N)),
                          ("kube_daemonset_status_updated_number_scheduled", np.full(N, nn)),
                          ("kube_daemonset_metadata_generation", np.ones(N)), ("kube_daemonset_status_observed_generation", np.ones(N))]:
                self.full(nm, dl, S, v)
        # HPA
        d = sim.deploy[HPA["name"]]
        hl = dict(namespace="shop", horizontalpodautoscaler=HPA["name"])
        cur = np.array(d["spec_hist"], float)
        des = np.array(d["desired_hist"], float)
        self.full("kube_horizontalpodautoscaler_info", dict(hl, scaletargetref_kind="Deployment", scaletargetref_name=HPA["name"]), S, np.ones(N))
        self.full("kube_horizontalpodautoscaler_spec_min_replicas", hl, S, np.full(N, float(HPA["min"])))
        self.full("kube_horizontalpodautoscaler_spec_max_replicas", hl, S, np.full(N, float(HPA["max"])))
        self.full("kube_horizontalpodautoscaler_status_current_replicas", hl, S, cur)
        self.full("kube_horizontalpodautoscaler_status_desired_replicas", hl, S, des)
        limited = np.array(d["limited_hist"], float)
        for cond, t_ in [("AbleToScale", np.ones(N)), ("ScalingActive", np.ones(N)), ("ScalingLimited", limited)]:
            self.full("kube_horizontalpodautoscaler_status_condition", dict(hl, condition=cond, status="true"), S, t_)
            self.full("kube_horizontalpodautoscaler_status_condition", dict(hl, condition=cond, status="false"), S, 1 - t_)
            self.full("kube_horizontalpodautoscaler_status_condition", dict(hl, condition=cond, status="unknown"), S, np.zeros(N))
        # PDBs
        for app, mn in PDB_MIN.items():
            ns = WORKLOADS[app]["ns"]
            ps = [p for p in sim.pods if p.app == app]
            pl = dict(namespace=ns, poddisruptionbudget=app)
            healthy = counts(ps, rdy)
            expected = counts(ps, alive)
            self.full("kube_poddisruptionbudget_status_current_healthy", pl, S, healthy)
            self.full("kube_poddisruptionbudget_status_desired_healthy", pl, S, np.full(N, float(mn)))
            self.full("kube_poddisruptionbudget_status_expected_pods", pl, S, expected)
            self.full("kube_poddisruptionbudget_status_pod_disruptions_allowed", pl, S, np.maximum(healthy - mn, 0))
        # PVC / PV
        self.full("kube_persistentvolumeclaim_status_phase", dict(namespace="payments", persistentvolumeclaim="data-payments-db-0", phase="Bound"), S, np.ones(N))
        for ph in ["Pending", "Lost"]:
            self.full("kube_persistentvolumeclaim_status_phase", dict(namespace="payments", persistentvolumeclaim="data-payments-db-0", phase=ph), S, np.zeros(N))
        for ph in ["Available", "Bound", "Failed", "Pending", "Released"]:
            self.full("kube_persistentvolume_status_phase", dict(persistentvolume="pvc-" + uid("pv")[:13], phase=ph), S, np.full(N, float(ph == "Bound")))
        # CronJob and Jobs
        cl = dict(namespace="batch", cronjob="nightly-report")
        self.full("kube_cronjob_info", dict(cl, schedule="0 2 * * *", concurrency_policy="Forbid"), S, np.ones(N))
        self.full("kube_cronjob_spec_suspend", cl, S, np.zeros(N))
        last_sched = np.full(N, NAN)
        last_succ = np.full(N, NAN)
        active = np.zeros(N)
        for j in sim.jobs:
            st = j["start"]
            end = j.get("end", N)
            last_sched[st:] = sim.ts(st)
            active[st:end] = 1
            if j["state"] == "succeeded":
                last_succ[j["end"]:] = sim.ts(j["end"])
        first = int(np.argmax(~np.isnan(last_sched)))
        self.add("kube_cronjob_status_active", cl, S, 0, active)
        self.add("kube_cronjob_status_last_schedule_time", cl, S, first, last_sched[first:])
        fs = int(np.argmax(~np.isnan(last_succ)))
        self.add("kube_cronjob_status_last_successful_time", cl, S, fs, last_succ[fs:])
        for j in sim.jobs:
            a = j["start"]
            b = j["deleted"] if j["deleted"] else N
            jl = dict(namespace="batch", job_name=j["name"])
            L = b - a
            end = j.get("end", N)
            act = np.zeros(L)
            act[: max(0, min(end, b) - a)] = 1
            succ = np.zeros(L)
            fail = np.zeros(L)
            if j["state"] == "succeeded":
                succ[end - a:] = 1
            if j["state"] == "failed":
                fail[end - a:] = 1
            # failed pods are counted as they happen
            failed_pods = np.zeros(L)
            for p in j["pods"]:
                for r in p.rec:
                    if r[1] == FAILED and a <= r[0] < b:
                        failed_pods[r[0] - a] += 1
            self.const("kube_job_info", jl, S, a, b)
            self.const("kube_job_owner", dict(jl, owner_kind="CronJob", owner_name="nightly-report", owner_is_controller="true"), S, a, b)
            self.const("kube_job_spec_completions", jl, S, a, b, 1)
            self.const("kube_job_spec_parallelism", jl, S, a, b, 1)
            self.add("kube_job_status_active", jl, S, a, act)
            self.add("kube_job_status_succeeded", jl, S, a, succ)
            self.add("kube_job_status_failed", jl, S, a, failed_pods)
            self.const("kube_job_status_start_time", jl, S, a, b, sim.ts(a))
            if j["state"] == "succeeded" and end < b:
                self.const("kube_job_status_completion_time", jl, S, end, b, sim.ts(end))
            for cond, v in [("true", fail), ("false", np.zeros(L)), ("unknown", np.zeros(L))]:
                self.add("kube_job_failed", dict(jl, condition=cond), S, a, v)
            for cond, v in [("true", succ), ("false", np.zeros(L)), ("unknown", np.zeros(L))]:
                self.add("kube_job_complete", dict(jl, condition=cond), S, a, v)

    # ------------------------------------------------------------------ frontend HTTP
    def frontend(self):
        sim, rng = self.sim, self.rng
        rows = np.array(sim.frontend_codes)  # rps, unavail, err503, browse, unavail_browse, slow, n_front
        shape = sim.load_shape
        les = ["0.1", "0.25", "0.5", "1", "2.5", "+Inf"]
        base_above = np.array([0.30, 0.03, 0.008, 0.0015, 0.0003, 0.0])
        for p in sim.pods:
            if p.app != "frontend":
                continue
            recs = [r for r in p.rec if r[2]]  # ready steps only serve traffic
            if not p.rec:
                continue
            a = p.rec[0][0]
            b = p.rec[-1][0] + 1
            L = b - a
            serve = np.zeros(L)
            for r in recs:
                serve[r[0] - a] = 1.0
            run = np.zeros(L, bool)
            for r in p.rec:
                run[r[0] - a] = r[4]
            src = f"pod:{p.name}:{p.uid}"
            for handler, col_rps, col_un, col_503, col_slow in [("/checkout", 0, 1, 2, 5), ("/browse", 3, 4, None, None)]:
                share = serve / rows[a:b, 6]
                n_req = rng.poisson(np.maximum(rows[a:b, col_rps] * STEP * share, 0))
                p502 = rows[a:b, col_un]
                p503 = rows[a:b, col_503] if col_503 is not None else np.zeros(L)
                p500 = np.full(L, 0.0003 if handler == "/checkout" else 0.0002)
                e502 = rng.binomial(n_req, np.clip(p502, 0, 1))
                rest = n_req - e502
                e503 = rng.binomial(rest, np.clip(p503, 0, 1))
                rest = rest - e503
                e500 = rng.binomial(rest, p500)
                ok = rest - e500
                for code, v in [("200", ok), ("500", e500), ("502", e502), ("503", e503)]:
                    self.add("http_requests_total", dict(handler=handler, code=code, method="GET" if handler == "/browse" else "POST"),
                             src, a, np.where(run, np.cumsum(v), NAN))
                slow = rows[a:b, col_slow] if col_slow is not None else np.zeros(L)
                load = 1 + 0.5 * shape[a:b]
                served = n_req - e502  # fast failures are fast
                cum_above = np.outer(load, base_above)
                cum_above[:, 1] += slow * 1.1
                cum_above[:, 2] += slow * 1.05
                cum_above[:, 3] += slow
                cum_above[:, 4] += slow * 0.6
                cum_above = np.clip(cum_above, 0, 1)
                cum_above = np.maximum.accumulate(cum_above[:, ::-1], axis=1)[:, ::-1]  # monotone in le
                below = 1 - cum_above
                total = np.cumsum(n_req)
                for k, le in enumerate(les):
                    cnt = e502 + rng.binomial(served, np.clip(below[:, k], 0, 1)) if le != "+Inf" else n_req
                    if k > 0 and le != "+Inf":
                        cnt = np.maximum(cnt, prev)
                    prev = cnt
                    self.add("http_request_duration_seconds_bucket", dict(handler=handler, le=le), src, a, np.where(run, np.cumsum(cnt), NAN))
                self.add("http_request_duration_seconds_count", dict(handler=handler), src, a, np.where(run, total, NAN))
                mean = 0.08 + 1.5 * slow
                self.add("http_request_duration_seconds_sum", dict(handler=handler), src, a, np.where(run, np.cumsum(n_req * mean), NAN))

    # ------------------------------------------------------------------ assemble
    def build(self):
        self.build_targets()
        self.node_exporter()
        self.kubelet()
        self.ksm()
        self.frontend()
        self.derived_events()
        self.scrape_gap_events()
        return self

    def scrape_gap_events(self):
        """Failed scrapes that no scripted event explains (random gaps, scrapes timing out on a busy node)."""
        sim = self.sim
        down = {n.name: np.array([r[3] for r in n.rec]) for n in sim.nodes}
        ksm = np.zeros(N, bool)
        for k in sim.ksm_fail:
            ksm[k] = True
        for t in self.targets.values():
            gap = t.present & ~t.ok
            node = t.labels.get("node")
            for n in sim.nodes:
                if t.labels["instance"].startswith(n.ip + ":"):
                    gap &= ~down[n.name]
                    node = n.name
            if t.key.startswith("pod:") and "kube-state-metrics" in t.key:
                gap &= ~ksm
            for a, b in runs(gap):
                objs = [f"instance={t.labels['instance']}", f"job={t.labels['job']}"]
                if "pod" in t.labels:
                    objs.append(f"pod={t.labels['pod']}")
                if node:
                    objs.append(f"node={node}")
                sim.ev("scrape_gap", "noise", a, b, objs, note=f"{b - a} failed scrape(s) of {t.labels['job']}")

    def derived_events(self):
        """Ground truth for conditions that emerge from load rather than from the timetable."""
        sim = self.sim
        d = sim.deploy[HPA["name"]]
        des = np.array(d["desired_hist"])
        for a, b in merge_runs(runs(des >= HPA["max"]), gap=20 * MIN):
            sim.ev("hpa_at_max", "ticket", a, b, ["horizontalpodautoscaler=checkout", "deployment=checkout"],
                   note="checkout HPA at its maximum of 6 replicas during the evening peak")
        for p in sim.pods:
            if not p.spec["cpu_lim"] or not p.cpu:
                continue
            idx = np.array([r[0] for r in p.cpu])
            thr = np.zeros(N)
            thr[idx] = [r[2] for r in p.cpu]
            for a, b in merge_runs(runs(thr > 0.15), gap=20 * MIN):
                if b - a >= 5 * MIN:
                    sim.ev("cpu_throttling", "ticket", a, b, [f"pod={p.name}"], note=f"{p.app} runs into its CPU limit at peak")
        for n in sim.nodes:
            for a, b in merge_runs(runs(self.conntrack[n.name] > 0.65), gap=20 * MIN):
                sim.ev("conntrack_high", "ticket", a, b, [f"node={n.name}", f"instance={n.ip}:9100"],
                       note="conntrack table above 65% of its limit at peak")

    def materialize_range(self, lo, hi):
        """Concrete series for steps [lo, hi): target labels applied, samples dropped where the scrape failed,
        label sets that occur in several lifetimes (a pod recreated with the same name) merged.
        Returns {(name, labels tuple): values of length hi - lo, NaN = no sample}."""
        out = {}
        L = hi - lo
        for name, labels, source, start, values in self.logical:
            a, b = max(lo, start), min(hi, start + len(values))
            if a >= b:
                continue
            seg = values[a - start:b - start]
            for tk in self.sources[source]:
                t = self.targets[tk]
                ok = t.present[a:b] & t.ok[a:b]
                if not ok.any():
                    continue
                if t.honor:
                    lab = dict(t.labels)
                    lab.update(labels)
                else:
                    lab = dict(labels)
                    lab.update(t.labels)
                key = (name, tuple(sorted(lab.items())))
                arr = out.get(key)
                if arr is None:
                    arr = out[key] = np.full(L, NAN)
                v = np.where(ok, seg, NAN)
                cur = arr[a - lo:b - lo]
                arr[a - lo:b - lo] = np.where(np.isnan(v), cur, v)
        for t in self.targets.values():
            pres = t.present[lo:hi]
            if not pres.any():
                continue
            key = ("up", tuple(sorted(t.labels.items())))
            arr = out.get(key)
            if arr is None:
                arr = out[key] = np.full(L, NAN)
            v = np.where(pres, t.ok[lo:hi].astype(float), NAN)
            arr[:] = np.where(np.isnan(v), arr, v)
        return out

    def materialize(self):
        """Yield (name, labels, start, values) per concrete series, after target labels and scrape gaps."""
        out = {}
        for name, labels, source, start, values in self.logical:
            for tk in self.sources[source]:
                t = self.targets[tk]
                end = start + len(values)
                ok = t.present[start:end] & t.ok[start:end]
                if not ok.any():
                    continue
                v = np.where(ok, values, NAN)
                if t.honor:
                    lab = dict(t.labels)
                    lab.update(labels)
                else:
                    lab = dict(labels)
                    lab.update(t.labels)
                key = (name, tuple(sorted(lab.items())))
                nz = np.where(~np.isnan(v))[0]
                s0, s1 = start + nz[0], start + nz[-1] + 1
                v = v[nz[0]:nz[-1] + 1]
                if key in out:
                    # same label set from another lifetime (a pod recreated with the same name): merge
                    os_, ov = out[key]
                    lo, hi = min(os_, s0), max(os_ + len(ov), s1)
                    m = np.full(hi - lo, NAN)
                    m[os_ - lo:os_ - lo + len(ov)] = ov
                    seg = m[s0 - lo:s1 - lo]
                    m[s0 - lo:s1 - lo] = np.where(np.isnan(v), seg, v)
                    out[key] = (lo, m)
                else:
                    out[key] = (s0, v)
        for t in self.targets.values():
            if not t.present.any():
                continue
            v = np.where(t.present, t.ok.astype(float), NAN)
            nz = np.where(t.present)[0]
            key = ("up", tuple(sorted(t.labels.items())))
            s0 = nz[0]
            vv = v[s0:nz[-1] + 1]
            if key in out:
                os_, ov = out[key]
                lo, hi = min(os_, s0), max(os_ + len(ov), s0 + len(vv))
                m = np.full(hi - lo, NAN)
                m[os_ - lo:os_ - lo + len(ov)] = ov
                seg = m[s0 - lo:s0 - lo + len(vv)]
                m[s0 - lo:s0 - lo + len(vv)] = np.where(np.isnan(vv), seg, vv)
                out[key] = (lo, m)
            else:
                out[key] = (s0, vv)
        return out


def runs(mask):
    """[start, end) index pairs of True runs."""
    m = np.concatenate([[False], np.asarray(mask, bool), [False]])
    d = np.diff(m.astype(int))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def merge_runs(rs, gap):
    out = []
    for a, b in rs:
        if out and a - out[-1][1] <= gap:
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def ema(x, n):
    a = 2 / (n + 1)
    out = np.empty_like(x)
    acc = x[0]
    for k in range(len(x)):
        acc = a * x[k] + (1 - a) * acc
        out[k] = acc
    return out
