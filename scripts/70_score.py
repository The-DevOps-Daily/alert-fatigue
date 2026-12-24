"""Stage 7: score one configuration on one week against the ground truth.

Attribution: an alert episode belongs to a ground-truth event when one of its label pairs
(node, instance, pod, deployment, job, ...) is among the event's objects and the alert became
active between 5 minutes before the event started and 15 minutes after it ended. When several
events match, the alert name's domain decides (a disk alert goes to the disk fill, not to the
batch job that ran on the same node), then the number of matching labels, then the closest
start. A label set that fires again within 30 minutes of resolving inherits the previous
episode's event: it is the same problem flapping.

usage: python3 scripts/70_score.py --work $WORK/seed-1 --truth results/seed-1/ground-truth.json --config kps-stock
"""
import argparse, json, os, re, statistics
from collections import Counter, defaultdict

HINTS = [  # alertname pattern -> event kinds that explain it best
    (r"Filesystem|Disk(May|Will)?Fill|OutOfDisk|DiskSpace|DiskPressure|NodePressure|Volume|Evict|Inodes", ["disk_fill", "db_backup", "nightly_batch"]),
    (r"PodNotHealthy|PodNotReady", ["disk_fill", "job_failed", "outage_a", "patch_reboot", "deploy"]),
    (r"CPU|Cpu|Load|Iowait|Steal|ContextSwitch|Saturation|DiskIO|DiskIo|UnusualDisk|MemoryPressure|PagesFault", ["nightly_batch", "cpu_steal", "patch_reboot"]),
    (r"Conntrack", ["conntrack_high"]),
    (r"Throttling", ["cpu_throttling"]),
    (r"Hpa", ["hpa_at_max"]),
    (r"Oom", ["oom_kill", "ksm_restart"]),
    (r"Job|Cronjob|CronJob", ["job_failed", "nightly_batch"]),
    (r"Target|Unreachable|NotReady|Rebooted|Clock|KubeletDown|Daemonset|DaemonSet", ["patch_reboot", "scrape_gap", "ksm_restart"]),
    (r"BudgetBurn", ["outage_a", "outage_b"]),
    (r"CrashLoop|ReplicasMismatch|Deployment|Replicaset|ContainerWaiting", ["outage_a", "deploy", "disk_fill", "patch_reboot"]),
]
PRE, POST, FLAP = 300, 900, 1800
NIGHT = lambda ts: (ts % 86400) // 3600 >= 22 or (ts % 86400) // 3600 < 7


def attribute(episodes, events):
    for ev in events:
        ev["_objs"] = set(ev["objects"])
    by_fp = defaultdict(list)
    for k, e in enumerate(episodes):
        by_fp[tuple(sorted(e["labels"].items()))].append(k)
    for ks in by_fp.values():
        ks.sort(key=lambda k: episodes[k]["active"])
        prev = None
        for k in ks:
            e = episodes[k]
            if prev is not None and prev["resolved"] is not None and e["active"] - prev["resolved"] <= FLAP and prev["event"] is not None:
                e["event"], e["refire"] = prev["event"], True
                prev = e
                continue
            e["refire"] = prev is not None and prev["resolved"] is not None and e["active"] - prev["resolved"] <= FLAP
            pairs = {f"{a}={b}" for a, b in e["labels"].items()}
            hint = next((kinds for pat, kinds in HINTS if re.search(pat, e["labels"]["alertname"])), [])
            best, best_key = None, None
            for j, ev in enumerate(events):
                if not (ev["start"] - PRE <= e["active"] <= ev["end"] + POST):
                    continue
                m = len(pairs & ev["_objs"])
                if m == 0:
                    continue
                key = (ev["kind"] in hint, -hint.index(ev["kind"]) if ev["kind"] in hint else 0, m, -abs(e["active"] - ev["start"]))
                if best_key is None or key > best_key:
                    best, best_key = j, key
            e["event"] = best
            prev = e


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--truth", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    truth = json.load(open(args.truth))
    ws, we = truth["week_start"], truth["week_end"]
    events = truth["events"]
    d = f"{args.work}/out/{args.config}"
    episodes = json.load(open(f"{d}/episodes.json"))
    notes = json.load(open(f"{d}/notifications.json"))
    attribute(episodes, events)
    cls = lambda k: "unexplained" if episodes[k]["event"] is None else events[episodes[k]["event"]]["cls"]
    kind = lambda k: "unexplained" if episodes[k]["event"] is None else events[episodes[k]["event"]]["kind"]

    inweek = [k for k, e in enumerate(episodes) if ws <= e["fired"] < we]
    excluded = {"Watchdog", "InfoInhibitor", "PrometheusAlertmanagerE2eDeadManSwitch"}
    inweek = [k for k in inweek if episodes[k]["labels"]["alertname"] not in excluded]
    dur = lambda e: (min(e["resolved"], we) if e["resolved"] is not None else we) - e["fired"]

    per_rule = defaultdict(lambda: dict(episodes=0, short=0, refire=0, series=set(), sev=None, kinds=Counter()))
    for k in inweek:
        e = episodes[k]
        r = per_rule[(e["labels"]["alertname"], e["labels"].get("severity", ""))]
        r["episodes"] += 1
        r["short"] += dur(e) < 300
        r["refire"] += bool(e.get("refire"))
        r["series"].add(tuple(sorted(e["labels"].items())))
        r["kinds"][kind(k)] += 1

    # notifications in the week
    notes = [n for n in notes if ws <= n["t"] < we]
    chat = [n for n in notes if n["receiver"] == "chat"]
    pager = [n for n in notes if n["receiver"] == "pager"]
    # pager incidents: PagerDuty-style dedup per group key (open on first firing, close on all-resolved)
    incidents, open_ = [], {}
    for n in sorted(pager, key=lambda n: n["t"]):
        g = (n["route"], json.dumps(n["group"]))
        n["opened"] = bool(n["firing"]) and g not in open_
        if n["firing"]:
            if g not in open_:
                open_[g] = dict(t=n["t"], group=n["group"], ids=list(n["firing_ids"]), close=None, updates=0)
                incidents.append(open_[g])
            else:
                open_[g]["updates"] += 1
                open_[g]["ids"] = sorted(set(open_[g]["ids"]) | set(n["firing_ids"]))
        else:
            if g in open_:
                open_[g]["close"] = n["t"]
                del open_[g]
    for inc in incidents:
        kinds = [kind(k) for k in inc["ids"]]
        classes = [cls(k) for k in inc["ids"]]
        first = [kind(k) for k in inc["ids"] if episodes[k]["fired"] <= inc["t"]] or kinds
        inc["kinds"] = sorted(set(kinds))
        inc["first_kinds"] = sorted(set(first))
        inc["actionable"] = "incident" in {cls(k) for k in inc["ids"] if episodes[k]["fired"] <= inc["t"]}
        inc["night"] = bool(NIGHT(inc["t"]))
        inc["alerts"] = sorted({episodes[k]["labels"]["alertname"] for k in inc["ids"]})
        inc.pop("ids")
    chat_kinds = Counter()
    chat_actionable = 0
    for n in chat:
        ks = {kind(k) for k in n["firing_ids"]}
        chat_kinds.update(ks)
        chat_actionable += any(cls(k) == "incident" for k in n["firing_ids"])

    # detection of each incident
    detection = {}
    for j, ev in enumerate(events):
        if ev["cls"] != "incident":
            continue
        ids = [k for k in range(len(episodes)) if episodes[k]["event"] == j]
        fp = {tuple(sorted(episodes[k]["labels"].items())) for k in ids}
        names = Counter(episodes[k]["labels"]["alertname"] for k in ids if episodes[k]["labels"]["alertname"] not in excluded)
        first_page = next((n for n in sorted(pager, key=lambda n: n["t"]) if any(episodes[k]["event"] == j for k in n["firing_ids"])), None)
        first_chat = next((n for n in sorted(chat, key=lambda n: n["t"]) if any(episodes[k]["event"] == j for k in n["firing_ids"])), None)
        ref = ev.get("impact_start") or ev["start"]
        detection[ev["kind"]] = dict(
            start=ev["start"], end=ev["end"], impact_start=ev.get("impact_start"), alert_series=len(fp), alertnames=dict(names),
            first_page_after_impact_min=None if first_page is None else round((first_page["t"] - ref) / 60, 1),
            first_chat_after_impact_min=None if first_chat is None else round((first_chat["t"] - ref) / 60, 1),
            first_page_min=None if first_page is None else round((first_page["t"] - ev["start"]) / 60, 1),
            first_page_opened_incident=None if first_page is None else first_page["opened"],
            first_page_alerts=None if first_page is None else sorted({episodes[k]["labels"]["alertname"] for k in first_page["firing_ids"] if episodes[k]["event"] == j}),
            first_chat_min=None if first_chat is None else round((first_chat["t"] - ev["start"]) / 60, 1),
            pager_notifications=sum(any(episodes[k]["event"] == j for k in n["firing_ids"]) for n in pager),
            chat_notifications=sum(any(episodes[k]["event"] == j for k in n["firing_ids"]) for n in chat))

    durations = [dur(episodes[k]) for k in inweek]
    summary = dict(
        config=args.config, seed=truth["seed"],
        episodes=len(inweek),
        alert_series=len({tuple(sorted(episodes[k]["labels"].items())) for k in inweek}),
        rules_that_fired=len({episodes[k]["labels"]["alertname"] for k in inweek}),
        short_under_5m=sum(d < 300 for d in durations),
        refires_within_30m=sum(bool(episodes[k].get("refire")) for k in inweek),
        median_episode_min=round(statistics.median(durations) / 60, 1) if durations else None,
        by_class=dict(Counter(cls(k) for k in inweek)),
        by_kind=dict(Counter(kind(k) for k in inweek).most_common()),
        chat_messages=len(chat), chat_with_incident=chat_actionable, chat_by_kind=dict(chat_kinds.most_common()),
        pager_notifications=len(pager), pages=len(incidents), pages_actionable=sum(i["actionable"] for i in incidents),
        pages_night=sum(i["night"] for i in incidents),
        pages_closed_within_15m=sum(1 for i in incidents if i["close"] is not None and i["close"] - i["t"] <= 900),
        page_kinds=dict(Counter(k for i in incidents for k in i["first_kinds"]).most_common()),
        detection=detection,
        per_rule={f"{a}|{s}": dict(episodes=v["episodes"], series=len(v["series"]), short_under_5m=v["short"], refires=v["refire"],
                                   kinds=dict(v["kinds"].most_common())) for (a, s), v in sorted(per_rule.items(), key=lambda x: -x[1]["episodes"])},
        incidents=incidents,
    )
    out = args.out or f"results/seed-{truth['seed']}/{args.config}.json"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(summary, open(out, "w"), indent=1)
    print(f"{args.config} seed {truth['seed']}: {summary['episodes']} episodes ({summary['short_under_5m']} <5m, {summary['refires_within_30m']} refires), "
          f"chat {summary['chat_messages']}, pages {summary['pages']} (actionable {summary['pages_actionable']}, night {summary['pages_night']}), "
          f"unexplained {summary['by_class'].get('unexplained', 0)}")
    for k, v in detection.items():
        print(f"  {k}: first page {v['first_page_min']} min {v['first_page_alerts']}, first chat {v['first_chat_min']} min, {v['alert_series']} alert series")


if __name__ == "__main__":
    main()
