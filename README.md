# alert-fatigue

```bash
scripts/00_fetch.sh            # Prometheus 3.17.0, Alertmanager 0.35.1, promtool (arm64 or amd64), SHA-256 checked
scripts/run_seed.sh 1          # one synthetic week: simulate, backfill, evaluate, score (20-30 min on a Raspberry Pi 4)
for s in 2 3 4; do scripts/run_seed.sh $s; done
python3 scripts/80_summary.py  # results/summary.md and results/charts.json
```

Binaries and work data go to `$AF_DIR` (default `~/.cache/alert-fatigue`, about 150 MB per week plus
300 MB of binaries). The scripts create it with mode 0700 and refuse a path that is not a directory you
own. For speed, point it at a tmpfs directory you own, for example `AF_DIR=$XDG_RUNTIME_DIR/af` if
that is large enough.

Python 3.11 with numpy and PyYAML. No Docker, no cluster, nothing paid.

Which pages from the stock Prometheus alert rule sets point at something a human needs to fix?
This repo builds a synthetic but detailed week of a small Kubernetes cluster, loads the stock
rules from **kube-prometheus-stack 96.9.4** and **awesome-prometheus-alerts** into a real
Prometheus, routes the alerts the way Alertmanager would, and scores every alert and page
against the ground truth of what happened that week.

The post that goes with it: [Alert Fatigue, Measured](https://devops-daily.com/posts/alert-fatigue-measured).

The claim and the predictions, written before the first run, are in [CLAIM.md](CLAIM.md).

## The week is synthetic

Nothing here comes from a production cluster. `scripts/sim/` simulates a 3-node shop cluster
(plus a monitoring node) at 30-second steps and writes what node-exporter, kube-state-metrics,
the kubelet/cAdvisor and the frontend would have exposed, with the label sets the
kube-prometheus-stack ServiceMonitors attach. Each seed is one week plus two quiet warm-up days.

| Event | When (seeded) | Class |
| --- | --- | --- |
| Bad checkout release: 20-40% of checkout requests fail, the pods leak memory and get OOM-killed, rolled back after 35-50 min | a weekday afternoon | incident |
| Payment dependency degrades: 15-30% 5xx and slow checkout for 35-55 min, no pod, node or resource signal | Friday or Saturday evening | incident |
| Debug logging fills `/` on one node at 1.5-2.2 GiB/h; kubelet image GC, DiskPressure, evictions; fixed the next morning | a weekday | incident |
| Patch night: every worker drained and rebooted, one at a time | one night, 03:00 | noise |
| Nightly report CronJob: CPU, iowait, temp files; fails 3 times on one night and the failed Job stays until someone deletes it | every night, 02:00 | noise / ticket |
| Nightly database dump onto the payments volume | every night, 01:00 | noise |
| Weekday deploys (Poisson, mean 3 a day), one with a slow image pull | 09:00-17:00 | noise |
| kube-state-metrics OOM-killed once, a payments-api container OOM-killed once, a noisy neighbour steals CPU once | random | noise / ticket |
| Evening peaks: checkout HPA at its maximum, the cart container against its CPU limit, conntrack above 65% | most evenings | ticket |
| Scrape failures: 1.5 in 10,000 scrapes, 2% for node-exporter and cAdvisor on the node running the batch job | always | noise |

Classes: an **incident** needs a human now, a **ticket** needs work in office hours, **noise**
needs nothing. `results/seed-N/ground-truth.json` lists every event with its time window and the
objects it touched (node, instance, pod, deployment, job).

## Stages

| Script | What it does |
| --- | --- |
| `scripts/10_generate.py` | Simulates the week (`sim/scenario.py` timetable, `sim/cluster.py` cluster, `sim/series.py` metrics and target labels) and backfills it 2 hours at a time with `promtool tsdb create-blocks-from openmetrics`. Writes `results/seed-N/ground-truth.json`. |
| `scripts/30_record.py` | Backfills the recording rules the alerts read (two from kube-prometheus-stack, the SLO ratios): evaluates each with a range query on the 30 s grid and backfills the result with `promtool`, in dependency order. |
| `scripts/40_query.py` | Starts Prometheus on the TSDB and range-queries every alerting rule expression over the week at a 30 s step. Samples and evaluations share one grid and the lookback is 20 s, so a missed scrape makes a series disappear for that evaluation, as a staleness marker would. |
| `scripts/50_alerts.py` | Port of the Prometheus alerting-rule state machine (`for`, `keep_firing_for`) applied per configuration. |
| `scripts/60_alertmanager.py` | Port of Alertmanager routing, grouping, group_wait / group_interval / repeat_interval, inhibition and the notification-log dedup rules. |
| `scripts/70_score.py` | Attributes every alert to a ground-truth event and counts chat messages, pages, night pages, flapping and time to the first page per incident. |
| `scripts/80_summary.py` | Aggregates every seed into `results/summary.md` and `results/charts.json`. |
| `scripts/85_sli_peaks.py` | Peak SLI error ratios during each outage, next to the burn-rate thresholds (`results/seed-N/sli-peaks.json`). Needs Prometheus on the seed's TSDB. |
| `scripts/live/` | The check of the two ports against a real Prometheus 3.17.0 and Alertmanager 0.35.1 (below). `run.sh` runs all of it. |

Configurations live in `configs.yaml`. None of them edits an upstream expression; they change
`for`, `keep_firing_for`, severity and routing, and one adds SLO burn-rate rules
(`rules/slo/`). `scripts/45_render_rules.py --config <name>` writes the rule file a
configuration loads, ready to copy.

## Results

`results/summary.md` has every number, per configuration and per week. Seed 1 is the week the
hygiene and slo configurations were designed on; seeds 2 to 4 are held out and were not used to
change anything. In the held-out weeks:

- awesome-stock sent 40 pages, 31 of them not for an incident (18 patch night, 10 scrape gaps,
  3 failed CronJob). awesome-slo sent 7, all for an incident.
- kps-stock sent no pages; kps-slo sent 5, all for an outage.
- Neither stock set paged either user-facing outage in any week. The slo configurations paged
  5 of the 6 held-out outages, 15 to 23 minutes after the first failed request.
- `for: 5m` delayed the disk-fill page by about 3.7 hours (or dropped it) in the hygiene and slo
  configurations: the first DiskPressure lasts about 5 minutes.
- The slo configurations missed the bad release in seed 3, which breaks the claim in
  [CLAIM.md](CLAIM.md) (see the known issue below for why it was short).

## Known issue: a routine deploy inside the outage (seed 3)

`sim/scenario.py` schedules weekday deploys at random and does not keep them out of the bad
release window. In seed 3 a normal checkout deploy came 12 minutes after the bad one and replaced
its pods, so the 1-minute checkout error ratio stayed above 1% for 14.5 minutes
(`minutes_1m_error_ratio_over_1pct` in `results/seed-3/sli-peaks.json`) while `ground-truth.json`
still records the outage for 49 minutes, until 4 minutes after the scheduled rollback. No other seed has a checkout deploy inside the outage. We
left it as it is: fixing it after seeing the held-out result would change a held-out week, most
likely in our favour.

## Live check

`scripts/live/run.sh <seed> <W> <k0> <configs...>` regenerates one week so that a 2-hour window
starts at wall-clock time W (a UTC 2-hour boundary), backfills everything before W into one
Prometheus per configuration, serves the window live from `scripts/live/exporter.py` for those
Prometheus servers to scrape, routes their alerts to real Alertmanagers, and then compares the
live `ALERTS` series and webhook notifications with what `50_alerts.py` and `60_alertmanager.py`
predict for the same window (`scripts/live/compare.py`, output `results/live-check.json`).

`results/MANIFEST.sha256` holds the SHA-256 of every script, config and rule file as they were when
seeds 1 to 4 were scored, at commit a5baa60 (`git checkout a5baa60 && sha256sum -c results/MANIFEST.sha256`).
Later commits changed only the default paths and the download checks. `scripts/80_summary.py` and `scripts/85_sli_peaks.py` were edited after seeds 1 to 4 ran and only read results; `scripts/live/run.sh` only drives the live check.

The recorded run (`results/live-check.json`, seed 1, window 14:00-16:00 on the simulated Thursday,
configs kps-stock, awesome-stock and kps-slo) used the scripts at commit a5baa60. All 32 alert
episodes the pipeline predicted fired live (fired 30-90 s later than predicted), with none extra,
and all 6 predicted notifications arrived with the same alerts (21-45 s later). The one extra live
notification is the slow-burn `CheckoutAvailabilityBudgetBurn` warning: the live servers have no
history of the recorded 5-minute ratio, so their 1d/3d averages cover only the window, and
`compare.py` leaves slow-burn alerts out on both sides.
