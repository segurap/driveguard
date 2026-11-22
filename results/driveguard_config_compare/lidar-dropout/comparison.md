# Configuration comparison

Generated: 2026-11-16T01:40:51-05:00
Comparable: **yes**

| | Autoware snapshot c200559 | Autoware 1.8.0 |
| --- | --- | --- |
| Run | `20261116-045158_shinjuku_lidar_dropout` | `20261116-050149_shinjuku_lidar_dropout` |
| Stack | autoware-a | autoware-b |
| Autoware commit | c200559 | 5b27e88 |
| Verdict | pass | pass |
| Reason | n/a | n/a |

## Autoware configurations

A and B are two source configurations of the Autoware autonomy stack. For the registered pair, A is the project reference and B is the older release selected as the second configuration. The labels do not imply a performance ranking.

| Description | Autoware snapshot c200559 | Autoware 1.8.0 |
| --- | --- | --- |
| Role | Reference team configuration | Second configuration, based on an older Autoware release |
| Release description | Pinned reference snapshot: Core 1.9.0, Universe 0.52.1, Launch 0.52.0; no overall release tag asserted | Autoware 1.8.0 |
| Top-level source commit | c2005594240cc60d7e143f4ddbbb5d266a8ee019 | 5b27e88e84683deb4afaf0aa917f80082a608871 |
| Declared Core source ref | 1.9.0 (f25f83c632c1984ec276c894c41857d4abc0dad8) | 1.8.0 |
| Declared Universe source ref | 0.52.1 (02a589200c1af644ca4b4cb3ed98695b4b62118b) | 0.51.0 |
| Declared Launch source ref | 0.52.0 (f942598d44b5769353167c76b784323d5c14c8c7) | 0.51.0 |
| Environment pin file | driveguard-env/pins.env | driveguard-env/pins-b.env |
| Component lockfile | driveguard-env/autoware.lock.repos | driveguard-env/autoware-b.lock.repos |

Top-level identity comes from the run record. Declared component refs above describe the associated environment lockfiles; the run did not independently hash every installed component. Core, Universe, and Launch have their own version numbers. A component tags were verified against official upstream refs on 2026-11-16; the top-level A commit had no exact tag match. Applied patches and manual runtime edits must be reviewed separately in the accompanying evidence notes.

## Metrics

Difference is the second configuration minus the first (B - A). Positive does not necessarily mean worse; these are descriptive differences, not causal performance rankings.

| Metric | Unit | Autoware snapshot c200559 | Autoware 1.8.0 | Difference (B - A) |
| --- | --- | --- | --- | --- |
| drive_sim_time_s | s | 193.17 | 172.67 | -20.5 |
| distance_traveled_m | m | 415.66 | 415.61 | -0.05 |
| max_speed_mps | m/s | 4.3 | 4.36 | 0.06 |
| final_distance_to_goal_m | m | 0.83 | 0.82 | -0.01 |
| time_to_stop_s | s | 0.02 | 3.55 | 3.53 |
| distance_after_fault_m | m | 0.0 | 11.04 | 11.04 |

## Caveats

- AWSIM traffic is not seeded, so other vehicles differ between runs; single-run metric differences include that noise.
