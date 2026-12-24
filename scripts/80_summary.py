"""Aggregate every scored configuration over all seeds into results/summary.md and results/charts.json.
Seed 1 is the week the tuned configurations were designed on; seeds 2+ are held out."""
import glob, json, os, statistics
from collections import defaultdict

root = os.path.join(os.path.dirname(__file__), "..")
rows = defaultdict(dict)
for f in sorted(glob.glob(f"{root}/results/seed-*/*.json")):
    if f.endswith(("ground-truth.json", "sli-peaks.json")):
        continue
    d = json.load(open(f))
    rows[d["config"]][d["seed"]] = d
order = ["kps-stock", "kps-hygiene", "kps-slo", "awesome-stock", "awesome-hygiene", "awesome-slo"]
seeds = sorted({s for r in rows.values() for s in r})
held = [s for s in seeds if s != 1]
out = ["# Results", "", f"Seeds: {seeds}. Seed 1 is the tuning week; seeds {held} are held out.", ""]


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.mean(xs), 1) if xs else None


def fmt(v):
    return "-" if v is None else (f"{v:g}" if isinstance(v, (int, float)) else str(v))


def row(name, ss):
    r = [rows[name][s] for s in ss if s in rows[name]]
    if not r:
        return None
    pages = [x["pages"] for x in r]
    act = [x["pages_actionable"] for x in r]
    return dict(
        config=name, weeks=len(r),
        alerts=mean([x["episodes"] for x in r]),
        short=mean([x["short_under_5m"] for x in r]),
        refires=mean([x["refires_within_30m"] for x in r]),
        chat=mean([x["chat_messages"] for x in r]),
        chat_incident=mean([x["chat_with_incident"] for x in r]),
        pages=mean(pages), pages_night=mean([x["pages_night"] for x in r]),
        pages_actionable=mean(act),
        actionable_share=round(100 * sum(act) / sum(pages), 0) if sum(pages) else None,
        **{f"{k}_paged": sum(1 for x in r if x["detection"].get(k, {}).get("first_page_min") is not None) for k in ["outage_a", "outage_b", "disk_fill"]},
        **{f"{k}_page_min": mean([x["detection"].get(k, {}).get("first_page_after_impact_min") for x in r]) for k in ["outage_a", "outage_b", "disk_fill"]},
        **{f"{k}_chat_min": mean([x["detection"].get(k, {}).get("first_chat_after_impact_min") for x in r]) for k in ["outage_a", "outage_b", "disk_fill"]},
    )


cols = [("config", "Configuration"), ("alerts", "Alerts fired"), ("short", "Resolved < 5 min"), ("refires", "Re-fired < 30 min"),
        ("chat", "Chat messages"), ("pages", "Pages"), ("pages_night", "Night pages"), ("pages_actionable", "Pages on an incident"),
        ("actionable_share", "% pages on an incident")]
det = [("config", "Configuration"), ("outage_a_paged", "Bad release paged"), ("outage_a_page_min", "min to page"),
       ("outage_b_paged", "Dependency outage paged"), ("outage_b_page_min", "min to page"),
       ("disk_fill_paged", "Disk fill paged"), ("disk_fill_page_min", "min to page"), ("disk_fill_chat_min", "min to first chat")]
charts = {}
for label, ss in [("Held-out weeks (mean per week)", held), ("Tuning week (seed 1)", [1]), ("All weeks (mean per week)", seeds)]:
    rs = [x for x in (row(n, ss) for n in order) if x]
    if not rs:
        continue
    out += [f"## {label}", "", "| " + " | ".join(c[1] for c in cols) + " |", "|" + " --- |" * len(cols)]
    out += ["| " + " | ".join(fmt(r[c[0]]) for c in cols) + " |" for r in rs]
    out += ["", "Detection (weeks in which the incident got a page; minutes from user impact, or from the start for the disk fill):", "",
            "| " + " | ".join(c[1] for c in det) + " |", "|" + " --- |" * len(det)]
    out += ["| " + " | ".join(fmt(r[c[0]]) for c in det) + " |" for r in rs]
    out.append("")
    charts[label] = rs
# every configuration on every week
pw = [("config", "Configuration"), ("seed", "Seed"), ("episodes", "Alerts"), ("chat_messages", "Chat"), ("pages", "Pages"),
      ("pages_actionable", "On an incident"), ("pages_night", "Night"), ("outage_a", "Bad release: min to page"),
      ("outage_b", "Dependency outage: min to page"), ("disk_fill", "Disk fill: min to page")]
out += ["## Every week", "", "Minutes from user impact (from the start for the disk fill); - = no page.", "",
        "| " + " | ".join(c[1] for c in pw) + " |", "|" + " --- |" * len(pw)]
for n in order:
    for s in seeds:
        if s not in rows[n]:
            continue
        x = rows[n][s]
        det_ = {k: x["detection"].get(k, {}).get("first_page_after_impact_min") for k in ["outage_a", "outage_b", "disk_fill"]}
        vals = [n, s, x["episodes"], x["chat_messages"], x["pages"], x["pages_actionable"], x["pages_night"], det_["outage_a"], det_["outage_b"], det_["disk_fill"]]
        out.append("| " + " | ".join(fmt(v) for v in vals) + " |")
out.append("")
# per-rule table for the stock configs, all weeks
for name in ["kps-stock", "awesome-stock"]:
    agg = defaultdict(lambda: defaultdict(float))
    for s, d in rows[name].items():
        for k, v in d["per_rule"].items():
            agg[k]["episodes"] += v["episodes"]
            agg[k]["short"] += v["short_under_5m"]
            agg[k]["refires"] += v["refires"]
            for kind, n in v["kinds"].items():
                agg[k]["kind:" + kind] += n
    out += [f"## {name}: alerts per rule, all {len(rows[name])} weeks", "", "| Rule | Severity | Alerts | Resolved < 5 min | Re-fired < 30 min | Main cause |", "| --- | --- | --- | --- | --- | --- |"]
    for k, v in sorted(agg.items(), key=lambda x: -x[1]["episodes"]):
        alert, sev = k.split("|")
        kinds = sorted(((n, kk[5:]) for kk, n in v.items() if kk.startswith("kind:")), reverse=True)
        out.append(f"| {alert} | {sev} | {int(v['episodes'])} | {int(v['short'])} | {int(v['refires'])} | {kinds[0][1]} ({int(kinds[0][0])}) |")
    out.append("")
open(f"{root}/results/summary.md", "w").write("\n".join(out) + "\n")
json.dump(charts, open(f"{root}/results/charts.json", "w"), indent=1)
print("\n".join(out[:40]))
