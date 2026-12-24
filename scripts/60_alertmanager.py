"""Stage 6: what Alertmanager sends for a list of alert episodes.

A port of the parts of Alertmanager 0.35 that decide notifications:
- routing tree (matchers, continue, inherited group_by / timers / receiver);
- aggregation groups: first flush after group_wait, then every group_interval; a group is
  removed once all its alerts are resolved and flushed;
- alerts are keyed by label fingerprint, so a label set that resolves and fires again
  between two flushes looks unchanged to the notification log;
- inhibition (source must be firing, `equal` labels must match, an alert never inhibits
  itself) and silences, applied at flush time;
- the DedupStage rules (notify on new firing alerts, on resolved alerts when send_resolved
  is set, when everything resolved, and after repeat_interval).

usage: python3 scripts/60_alertmanager.py --work $WORK/seed-1 --config kps-stock
"""
import argparse, heapq, json, os, re, sys

import yaml

sys.path.insert(0, os.path.dirname(__file__))
from importlib import import_module

seconds = import_module("50_alerts").seconds

MATCHER = re.compile(r'^\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*(=~|!~|!=|=)\s*"?(.*?)"?\s*$')


class Matcher:
    def __init__(self, s):
        m = MATCHER.match(s)
        self.name, self.op, self.value = m.group(1), m.group(2), m.group(3)
        if "~" in self.op:
            self.re = re.compile(f"^(?:{self.value})$")

    def ok(self, labels):
        v = labels.get(self.name, "")
        if self.op == "=":
            return v == self.value
        if self.op == "!=":
            return v != self.value
        if self.op == "=~":
            return bool(self.re.match(v))
        return not self.re.match(v)


def all_match(ms, labels):
    return all(m.ok(labels) for m in ms)


class Route:
    def __init__(self, d, parent=None, path="0"):
        p = parent
        self.path = path
        self.receiver = d.get("receiver", p.receiver if p else None)
        self.group_by = d.get("group_by", p.group_by if p else [])
        self.group_wait = seconds(d.get("group_wait", p.group_wait if p else "30s"))
        self.group_interval = seconds(d.get("group_interval", p.group_interval if p else "5m"))
        self.repeat = seconds(d.get("repeat_interval", p.repeat if p else "4h"))
        self.cont = d.get("continue", False)
        self.matchers = [Matcher(m) for m in d.get("matchers", [])]
        self.routes = [Route(c, self, f"{path}.{i}") for i, c in enumerate(d.get("routes", []))]

    def match(self, labels):
        """Alertmanager's Route.Match: depth-first, first match wins unless continue."""
        if not all_match(self.matchers, labels):
            return []
        out = []
        for c in self.routes:
            r = c.match(labels)
            out += r
            if r and not c.cont:
                break
        return out or [self]

    def key(self, labels):
        if self.group_by == ["..."]:
            g = tuple(sorted(labels.items()))
        else:
            g = tuple((k, labels.get(k, "")) for k in sorted(self.group_by))
        return (self.path, g)


class Inhibit:
    def __init__(self, d):
        self.src = [Matcher(m) for m in d.get("source_matchers", [])]
        self.tgt = [Matcher(m) for m in d.get("target_matchers", [])]
        self.equal = d.get("equal", [])


def fp(labels):
    return tuple(sorted(labels.items()))


def simulate(episodes, am, end, silences=()):
    route = Route(am["route"])
    receivers = {}
    for r in am.get("receivers", []):
        sr = None
        for kind, default in [("webhook_configs", True), ("pagerduty_configs", True), ("slack_configs", False)]:
            for c in r.get(kind, []):
                sr = c.get("send_resolved", default)
        receivers[r["name"]] = sr  # None = no integration ("null" receiver)
    inhibits = [Inhibit(d) for d in am.get("inhibit_rules", [])]

    # every alert state change, in time order
    changes = []
    for k, e in enumerate(episodes):
        changes.append((e["fired"], 0, k, "fire"))
        if e["resolved"] is not None:
            changes.append((e["resolved"], 0, k, "resolve"))
    changes.sort()
    heap = []  # (time, order, kind, payload)
    for t, o, k, kind in changes:
        heap.append((t, 0, k, kind))
    heapq.heapify(heap)

    groups = {}  # key -> dict(route, alerts{fp: episode idx}, next)
    nflog = {}  # (receiver, key) -> (firing fps, resolved fps, ts)
    active = {}  # fp -> episode idx of the latest instance (for inhibition sources)
    notes = []
    seq = 0

    def is_resolved(k, t):
        r = episodes[k]["resolved"]
        return r is not None and r <= t

    src_sets = [dict() for _ in inhibits]  # per inhibit rule: fp -> latest episode matching its source side
    tgt_cache = {}

    def muted(k, t):
        lab = episodes[k]["labels"]
        for s in silences:
            if s["start"] <= t < s["end"] and all_match(s["matchers"], lab):
                return True
        for n, ih in enumerate(inhibits):
            ck = (n, k)
            if ck not in tgt_cache:
                tgt_cache[ck] = (all_match(ih.tgt, lab), all_match(ih.src, lab))
            is_tgt, both = tgt_cache[ck]
            if not is_tgt:
                continue
            for f, j in src_sets[n].items():
                if j == k and both:
                    continue
                if is_resolved(j, t) or episodes[j]["fired"] > t:
                    continue
                sl = episodes[j]["labels"]
                if all(sl.get(e, "") == lab.get(e, "") for e in ih.equal):
                    return True
        return False

    while heap:
        t, _, payload, kind = heapq.heappop(heap)
        if t > end:
            break
        if kind in ("fire", "resolve"):
            k = payload
            e = episodes[k]
            f = fp(e["labels"])
            if kind == "fire":
                active[f] = k
                for n, ih in enumerate(inhibits):
                    if all_match(ih.src, e["labels"]):
                        src_sets[n][f] = k
            for r in route.match(e["labels"]):
                key = r.key(e["labels"])
                g = groups.get(key)
                if kind == "resolve":
                    if g and g["alerts"].get(f) == k:
                        pass  # the stored instance now carries its resolved time
                    continue
                if g is None:
                    seq += 1
                    g = groups[key] = dict(route=r, alerts={}, gen=seq)
                    heapq.heappush(heap, (t + r.group_wait, 1, (key, g["gen"]), "flush"))
                g["alerts"][f] = k
            continue
        # flush
        key, gen = payload
        g = groups.get(key)
        if g is None or g["gen"] != gen:
            continue
        r = g["route"]
        ks = list(g["alerts"].values())
        unmuted = [k for k in ks if not muted(k, t)]
        firing = {fp(episodes[k]["labels"]) for k in unmuted if not is_resolved(k, t)}
        resolved = {fp(episodes[k]["labels"]) for k in unmuted if is_resolved(k, t)}
        recv = r.receiver
        sr = receivers.get(recv)
        ent = nflog.get((recv, key))
        if ent is None:
            need = len(firing) > 0
        elif not firing <= ent[0]:
            need = True
        elif len(firing) == 0:
            need = len(ent[0]) > 0
        elif sr and not resolved <= ent[1]:
            need = True
        else:
            need = ent[2] < t - r.repeat
        if need:
            if sr is not None and (firing or sr):
                notes.append(dict(t=t, receiver=recv, group=list(key[1]), route=key[0],
                                  firing=[episodes[k]["labels"] for k in ks if fp(episodes[k]["labels"]) in firing],
                                  firing_ids=[k for k in ks if fp(episodes[k]["labels"]) in firing],
                                  resolved=[episodes[k]["labels"] for k in ks if fp(episodes[k]["labels"]) in resolved] if sr else []))
            nflog[(recv, key)] = (firing, resolved, t)
        # resolved alerts leave the group after a successful flush
        for k in ks:
            if is_resolved(k, t):
                f = fp(episodes[k]["labels"])
                if g["alerts"].get(f) == k:
                    del g["alerts"][f]
        if not g["alerts"]:
            del groups[key]
        else:
            heapq.heappush(heap, (t + r.group_interval, 1, (key, gen), "flush"))
    return notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    cfg = import_module("50_alerts").load_config(args.config)
    root = os.path.join(os.path.dirname(__file__), "..")
    am = yaml.safe_load(open(os.path.join(root, cfg["alertmanager"])))
    episodes = json.load(open(f"{args.work}/out/{args.config}/episodes.json"))
    from sim.scenario import N_STEPS, STEP
    t0 = json.load(open(f"{args.work}/meta.json"))["t0"]
    notes = simulate(episodes, am, t0 + N_STEPS * STEP)
    json.dump(notes, open(f"{args.work}/out/{args.config}/notifications.json", "w"))
    by = {}
    for n in notes:
        by[n["receiver"]] = by.get(n["receiver"], 0) + 1
    print(f"{args.config}: {len(notes)} notifications {by}")


if __name__ == "__main__":
    main()
