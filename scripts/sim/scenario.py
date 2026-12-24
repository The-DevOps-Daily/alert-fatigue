"""The timetable of one synthetic week: what happens, when, and with what magnitude.

Everything random comes from numpy's PCG64 seeded with the week's seed. The cluster
simulator (cluster.py) turns this timetable into metrics.
"""
import numpy as np

STEP = 30  # seconds between samples and between rule evaluations
DAY = 86400 // STEP  # steps per day
HOUR = 3600 // STEP
MIN = 60 // STEP  # 2 steps
WARMUP_DAYS = 2  # quiet days before the measured week (long rule windows need history)
WEEK_DAYS = 7
N_STEPS = (WARMUP_DAYS + WEEK_DAYS) * DAY
DAYNAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def at(day, hh, mm=0.0):
    """Step index of a time in the measured week. day 0 is Monday; negative days are warm-up."""
    return int(round((WARMUP_DAYS + day) * DAY + (hh * 60 + mm) * 60 / STEP))


def build(seed):
    rng = np.random.default_rng(seed)
    u = lambda a, b: float(rng.uniform(a, b))
    s = {"seed": seed}

    # Traffic: one random peak factor per day (warm-up days included).
    s["day_factor"] = [u(0.9, 1.25) for _ in range(WARMUP_DAYS + WEEK_DAYS)]
    s["base_checkout_rps"] = 40.0

    # Nightly CronJob at 02:00 every night, including the warm-up nights.
    fail_night = int(rng.integers(0, 7))
    batch = []
    for d in range(-WARMUP_DAYS, WEEK_DAYS):
        batch.append(dict(
            start=at(d, 2, u(0, 3)), dur=int(u(18, 32) * MIN), cpu=u(2.8, 3.6), iowait=u(0.05, 0.2),
            load_extra=u(2, 6), tmp_gb=u(6, 12), io_util=u(0.5, 0.95), queue=u(2, 12),
            fail=(d == fail_night),
        ))
    s["batch"] = batch
    s["failed_job_cleanup"] = at(next_weekday(fail_night), 10, 30)

    # Nightly database dump onto the payments-db volume.
    s["backup"] = [dict(start=at(d, 1, u(0, 2)), gb=u(3, 5)) for d in range(-WARMUP_DAYS, WEEK_DAYS)]

    # Weekday deploys, 09:00-17:00.
    services = ["frontend", "checkout", "cart", "catalog", "payments-api"]
    deploys = []
    for d in range(5):
        for _ in range(int(rng.poisson(3))):
            deploys.append(dict(step=at(d, u(9, 17)), service=services[int(rng.integers(0, 5))], kind="normal"))
    deploys.sort(key=lambda x: x["step"])
    if deploys:
        k = int(rng.integers(0, len(deploys)))
        deploys[k]["kind"] = "slow_pull"
        deploys[k]["pull_steps"] = int(u(4, 9) * MIN)

    # Outage A: a bad checkout release that passes readiness.
    a_day = int(rng.integers(1, 4))
    a_start = at(a_day, u(13, 16))
    # It returns 500 on a share of checkout requests and leaks memory until the container is OOM-killed.
    s["outage_a"] = dict(start=a_start, crash_after=int(rng.integers(8, 15)), err_rate=u(0.2, 0.4),
                         rollback=a_start + int(u(35, 50) * MIN))
    deploys.append(dict(step=a_start, service="checkout", kind="bad"))
    deploys.append(dict(step=s["outage_a"]["rollback"], service="checkout", kind="rollback"))
    deploys.sort(key=lambda x: x["step"])
    s["deploys"] = deploys

    # Outage B: the payment dependency degrades. No pod, node or resource signal at all.
    b_day = int(rng.integers(4, 6))
    b_start = at(b_day, u(18, 20.5))
    s["outage_b"] = dict(start=b_start, end=b_start + int(u(35, 55) * MIN), err=u(0.15, 0.30), slow=u(0.15, 0.30))

    # Disk fill: debug logging left on writes to the root filesystem of one node.
    f_day = int(rng.integers(0, 3))
    f_node = int(rng.integers(0, 3))
    s["disk_fill"] = dict(node=f_node, start=at(f_day, u(9.5, 12)), gb_per_h=u(1.5, 2.2),
                          fix=at(f_day + 1, u(9.5, 10)), image_gc_gb=u(5, 8))

    # Patch night: every node is drained and rebooted, one at a time, from 03:00.
    p_day = int(rng.integers(1, 4))
    s["patch"] = dict(start=at(p_day, 3, u(0, 5)), order=[int(x) for x in rng.permutation(3)],
                      down=[int(u(3, 5) * MIN) for _ in range(3)])

    # kube-state-metrics is OOM-killed once: two failed scrapes.
    s["ksm_restart"] = at(int(rng.integers(0, 7)), u(0, 24))
    # One payments-api container is OOM-killed once.
    s["oom"] = at(int(rng.integers(0, 7)), u(0, 24))
    # A noisy neighbour steals CPU from one node once.
    s["steal"] = dict(node=int(rng.integers(0, 3)), start=at(int(rng.integers(0, 7)), u(0, 24)),
                      dur=int(u(6, 20) * MIN), pct=u(8, 18))
    # Connection-tracking pressure differs per cluster; one factor per week.
    s["conntrack_factor"] = u(1.0, 1.5)
    s["cart_demand"] = u(0.9, 1.15)  # how close the cart container runs to its CPU limit at peak
    s["scrape_fail_p"] = 1.5e-4  # per target per scrape, background
    return s


def next_weekday(d):
    while d % 7 >= 5:
        d += 1
    return d
