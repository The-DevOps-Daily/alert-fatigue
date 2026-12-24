# Claim and predictions

Written before the first measured run (2026-12-23).

## Claim

On a realistic week of a small Kubernetes cluster, most pages produced by the stock alert
rule sets do not point at anything a human needs to fix, and a few changes that need no new
PromQL (routing by severity, `keep_firing_for`, inhibition, and paging on SLO burn rate
instead of causes) cut pages by more than half without missing a user-facing outage.

## What would prove it wrong

- More than half of the stock pages point at one of the three incidents that need a human.
- The tuned configuration misses one of the two user-facing outages, or pages more than
  10 minutes later than the stock rules do.
- The cut holds on the week it was tuned on but not on the held-out weeks.

## Method decisions made before running

- The week is synthetic. Every incident, deploy, reboot and noise source comes from a seeded
  generator (`scripts/sim/`), and its ground truth (what happened, when, to which objects,
  and whether it needed a human) is written next to the data.
- Real Prometheus 3.17.0 evaluates the real rule expressions over the backfilled data.
  The `for` / `keep_firing_for` state machine and the Alertmanager grouping, inhibition and
  repeat logic are ported to Python and checked against a live Prometheus + Alertmanager run.
- Tuning happens on seed 1 only. Seeds 2 to 4 are held out and reported as the result.
- The tuned configurations change routing, `for`, `keep_firing_for`, severity and
  inhibition, and add SLO burn-rate rules. They do not edit any upstream expression.
- The world is open loop: nobody reacts to the alerts. Incidents end when the script says.

## Predictions

- awesome-prometheus-alerts pages much more than kube-prometheus-stack, because many of its
  rules are `critical` with `for` of 0 to 2 minutes.
- kube-prometheus-stack pages rarely, because almost all of its rules are `warning`, and it
  does not page for either user-facing outage.
- No cause-based rule in either set fires for the dependency outage (outage B).
- Most stock pages come from the patch night, the nightly batch job and scrape gaps.
