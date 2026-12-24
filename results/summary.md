# Results

Seeds: [1, 2, 3, 4]. Seed 1 is the tuning week; seeds [2, 3, 4] are held out.

## Held-out weeks (mean per week)

| Configuration | Alerts fired | Resolved < 5 min | Re-fired < 30 min | Chat messages | Pages | Night pages | Pages on an incident | % pages on an incident |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| kps-stock | 169.7 | 100.3 | 130.3 | 44 | 0 | 0 | 0 | - |
| kps-hygiene | 37.3 | 0 | 5.7 | 17.3 | 0 | 0 | 0 | - |
| kps-slo | 40.3 | 0 | 5.7 | 17.7 | 1.7 | 0 | 1.7 | 100 |
| awesome-stock | 147.3 | 55.7 | 52.3 | 59 | 13.3 | 11.3 | 3 | 22 |
| awesome-hygiene | 75.7 | 0 | 6 | 42 | 4.3 | 2.3 | 2 | 46 |
| awesome-slo | 78.7 | 0 | 6 | 51 | 2.3 | 0 | 2.3 | 100 |

Detection (weeks in which the incident got a page; minutes from user impact, or from the start for the disk fill):

| Configuration | Bad release paged | min to page | Dependency outage paged | min to page | Disk fill paged | min to page | min to first chat |
| --- | --- | --- | --- | --- | --- | --- | --- |
| kps-stock | 0 | - | 0 | - | 0 | - | 992.8 |
| kps-hygiene | 0 | - | 0 | - | 0 | - | 992.8 |
| kps-slo | 2 | 18 | 3 | 21.2 | 0 | - | 992.8 |
| awesome-stock | 0 | - | 0 | - | 3 | 1097.3 | 146.5 |
| awesome-hygiene | 0 | - | 0 | - | 2 | 1273.2 | 149.5 |
| awesome-slo | 2 | 18 | 3 | 21.2 | 2 | 1273.2 | 149.5 |

## Tuning week (seed 1)

| Configuration | Alerts fired | Resolved < 5 min | Re-fired < 30 min | Chat messages | Pages | Night pages | Pages on an incident | % pages on an incident |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| kps-stock | 193 | 104 | 157 | 48 | 1 | 0 | 1 | 100 |
| kps-hygiene | 50 | 0 | 15 | 23 | 1 | 0 | 1 | 100 |
| kps-slo | 54 | 0 | 15 | 24 | 3 | 0 | 3 | 100 |
| awesome-stock | 215 | 77 | 94 | 80 | 16 | 16 | 4 | 25 |
| awesome-hygiene | 109 | 0 | 20 | 54 | 7 | 7 | 3 | 43 |
| awesome-slo | 113 | 0 | 20 | 65 | 3 | 1 | 3 | 100 |

Detection (weeks in which the incident got a page; minutes from user impact, or from the start for the disk fill):

| Configuration | Bad release paged | min to page | Dependency outage paged | min to page | Disk fill paged | min to page | min to first chat |
| --- | --- | --- | --- | --- | --- | --- | --- |
| kps-stock | 0 | - | 0 | - | 1 | 1260 | 784.5 |
| kps-hygiene | 0 | - | 0 | - | 1 | 1260 | 787.5 |
| kps-slo | 1 | 19 | 1 | 17 | 1 | 1260 | 787.5 |
| awesome-stock | 0 | - | 0 | - | 1 | 865 | 123 |
| awesome-hygiene | 0 | - | 0 | - | 1 | 1089 | 124.5 |
| awesome-slo | 1 | 19 | 1 | 17 | 1 | 1089 | 124.5 |

## All weeks (mean per week)

| Configuration | Alerts fired | Resolved < 5 min | Re-fired < 30 min | Chat messages | Pages | Night pages | Pages on an incident | % pages on an incident |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| kps-stock | 175.5 | 101.2 | 137 | 45 | 0.2 | 0 | 0.2 | 100 |
| kps-hygiene | 40.5 | 0 | 8 | 18.8 | 0.2 | 0 | 0.2 | 100 |
| kps-slo | 43.8 | 0 | 8 | 19.2 | 2 | 0 | 2 | 100 |
| awesome-stock | 164.2 | 61 | 62.8 | 64.2 | 14 | 12.5 | 3.2 | 23 |
| awesome-hygiene | 84 | 0 | 9.5 | 45 | 5 | 3.5 | 2.2 | 45 |
| awesome-slo | 87.2 | 0 | 9.5 | 54.5 | 2.5 | 0.2 | 2.5 | 100 |

Detection (weeks in which the incident got a page; minutes from user impact, or from the start for the disk fill):

| Configuration | Bad release paged | min to page | Dependency outage paged | min to page | Disk fill paged | min to page | min to first chat |
| --- | --- | --- | --- | --- | --- | --- | --- |
| kps-stock | 0 | - | 0 | - | 1 | 1260 | 940.8 |
| kps-hygiene | 0 | - | 0 | - | 1 | 1260 | 941.5 |
| kps-slo | 3 | 18.3 | 4 | 20.1 | 1 | 1260 | 941.5 |
| awesome-stock | 0 | - | 0 | - | 4 | 1039.2 | 140.6 |
| awesome-hygiene | 0 | - | 0 | - | 3 | 1211.8 | 143.2 |
| awesome-slo | 3 | 18.3 | 4 | 20.1 | 3 | 1211.8 | 143.2 |

## Every week

Minutes from user impact (from the start for the disk fill); - = no page.

| Configuration | Seed | Alerts | Chat | Pages | On an incident | Night | Bad release: min to page | Dependency outage: min to page | Disk fill: min to page |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| kps-stock | 1 | 193 | 48 | 1 | 1 | 0 | - | - | 1260 |
| kps-stock | 2 | 128 | 27 | 0 | 0 | 0 | - | - | - |
| kps-stock | 3 | 235 | 57 | 0 | 0 | 0 | - | - | - |
| kps-stock | 4 | 146 | 48 | 0 | 0 | 0 | - | - | - |
| kps-hygiene | 1 | 50 | 23 | 1 | 1 | 0 | - | - | 1260 |
| kps-hygiene | 2 | 32 | 13 | 0 | 0 | 0 | - | - | - |
| kps-hygiene | 3 | 45 | 22 | 0 | 0 | 0 | - | - | - |
| kps-hygiene | 4 | 35 | 17 | 0 | 0 | 0 | - | - | - |
| kps-slo | 1 | 54 | 24 | 3 | 3 | 0 | 19 | 17 | 1260 |
| kps-slo | 2 | 35 | 13 | 2 | 2 | 0 | 21 | 22 | - |
| kps-slo | 3 | 47 | 22 | 1 | 1 | 0 | - | 19 | - |
| kps-slo | 4 | 39 | 18 | 2 | 2 | 0 | 15 | 22.5 | - |
| awesome-stock | 1 | 215 | 80 | 16 | 4 | 16 | - | - | 865 |
| awesome-stock | 2 | 126 | 41 | 15 | 4 | 12 | - | - | 1103.5 |
| awesome-stock | 3 | 155 | 64 | 12 | 1 | 12 | - | - | 1188 |
| awesome-stock | 4 | 161 | 72 | 13 | 4 | 10 | - | - | 1000.5 |
| awesome-hygiene | 1 | 109 | 54 | 7 | 3 | 7 | - | - | 1089 |
| awesome-hygiene | 2 | 68 | 35 | 6 | 3 | 3 | - | - | 1327.5 |
| awesome-hygiene | 3 | 75 | 42 | 2 | 0 | 2 | - | - | - |
| awesome-hygiene | 4 | 84 | 49 | 5 | 3 | 2 | - | - | 1219 |
| awesome-slo | 1 | 113 | 65 | 3 | 3 | 1 | 19 | 17 | 1089 |
| awesome-slo | 2 | 71 | 46 | 3 | 3 | 0 | 21 | 22 | 1327.5 |
| awesome-slo | 3 | 77 | 47 | 1 | 1 | 0 | - | 19 | - |
| awesome-slo | 4 | 88 | 60 | 3 | 3 | 0 | 15 | 22.5 | 1219 |

## kps-stock: alerts per rule, all 4 weeks

| Rule | Severity | Alerts | Resolved < 5 min | Re-fired < 30 min | Main cause |
| --- | --- | --- | --- | --- | --- |
| NodeHighNumberConntrackEntriesUsed | warning | 563 | 395 | 501 | conntrack_high (563) |
| CPUThrottlingHigh | info | 110 | 8 | 47 | cpu_throttling (110) |
| NodeSystemSaturation | warning | 8 | 1 | 0 | nightly_batch (8) |
| NodeFilesystemSpaceFillingUp | warning | 6 | 0 | 0 | disk_fill (6) |
| KubeJobFailed | warning | 5 | 0 | 0 | job_failed (5) |
| KubeNodePressure | info | 3 | 0 | 0 | disk_fill (3) |
| KubeNodeEviction | info | 3 | 0 | 0 | disk_fill (3) |
| NodeFilesystemSpaceFillingUp | critical | 1 | 0 | 0 | disk_fill (1) |
| NodeFilesystemAlmostOutOfSpace | warning | 1 | 0 | 0 | disk_fill (1) |
| NodeFilesystemAlmostOutOfSpace | critical | 1 | 0 | 0 | disk_fill (1) |
| KubeHpaMaxedOut | warning | 1 | 1 | 0 | hpa_at_max (1) |

## awesome-stock: alerts per rule, all 4 weeks

| Rule | Severity | Alerts | Resolved < 5 min | Re-fired < 30 min | Main cause |
| --- | --- | --- | --- | --- | --- |
| HostConntrackLimit | warning | 135 | 37 | 84 | conntrack_high (135) |
| KubernetesHpaScaleMaximum | info | 97 | 23 | 65 | hpa_at_max (97) |
| PrometheusTargetMissing | critical | 60 | 60 | 0 | patch_reboot (60) |
| KubernetesPodCrashLooping | warning | 57 | 42 | 45 | outage_a (57) |
| HostContextSwitchingHigh | warning | 43 | 9 | 16 | nightly_batch (43) |
| HostCpuHighIowait | warning | 37 | 13 | 16 | nightly_batch (37) |
| KubernetesContainerOomKiller | warning | 26 | 3 | 6 | outage_a (18) |
| HostHighCpuLoad | warning | 25 | 1 | 0 | nightly_batch (25) |
| HostUnusualDiskIo | warning | 22 | 6 | 3 | nightly_batch (22) |
| KubernetesPodNotHealthy | critical | 21 | 0 | 0 | job_failed (12) |
| KubernetesVolumeFullInFourDays | warning | 20 | 2 | 1 | db_backup (20) |
| PrometheusTargetFlapping | critical | 17 | 9 | 2 | scrape_gap (17) |
| KubernetesHpaScaleInability | warning | 16 | 11 | 9 | hpa_at_max (16) |
| HostCpuLoadSaturation | warning | 13 | 4 | 0 | nightly_batch (13) |
| HostRebooted | info | 12 | 12 | 0 | patch_reboot (12) |
| HostDiskMayFillIn24Hours | warning | 11 | 2 | 3 | disk_fill (11) |
| HostDiskIoSaturation | warning | 9 | 6 | 1 | nightly_batch (9) |
| HostOomKillDetected | warning | 8 | 0 | 0 | oom_kill (4) |
| KubernetesNodeDiskPressure | critical | 7 | 4 | 0 | disk_fill (7) |
| KubernetesCronjobFailing | critical | 5 | 0 | 0 | job_failed (5) |
| KubernetesJobFailed | warning | 5 | 0 | 0 | job_failed (5) |
| HostCpuStealNoisyNeighbor | warning | 4 | 0 | 0 | cpu_steal (4) |
| HostCpuIsUnderutilized | info | 4 | 0 | 0 | unexplained (3) |
| HostOutOfDiskSpace | critical | 3 | 0 | 0 | disk_fill (3) |

