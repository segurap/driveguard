# Lidar evidence review

See [comparison.md](comparison.md) for the generated scorecard and [provenance.json](provenance.json) for archive and extracted-file checksums.

Both inputs are valid scored launch-mode runs, with verified profile identities. The comparison engine checks semantic scenario equality, simulator/map pins, fault configuration, and distinct stack identities.

## Software under test

- **Autoware A:** A: reference team configuration. Pinned reference snapshot: Core 1.9.0, Universe 0.52.1, Launch 0.52.0; no overall release tag asserted; top-level commit `c2005594240cc60d7e143f4ddbbb5d266a8ee019`.
- **Autoware B:** B: second configuration, based on an older Autoware release. Autoware 1.8.0; top-level commit `5b27e88e84683deb4afaf0aa917f80082a608871`.
The scorecard lists declared Core, Universe, and Launch lockfile refs. These describe two source configurations of the same Autoware stack; the run verifies top-level identity, not every installed component or manual edit.

## Additional observations

| Observation | A | B |
| --- | --- | --- |
| Recorded MRM state transitions | 17 | 23 |
| Startup to engagement, wall seconds | 259 | 206 |
| Traffic-light readiness wait, wall seconds | 0 | 1 |
| Driving interval, wall seconds | 180 | 163 |

MRM transitions include startup and recovery states; these counts are not counts of distinct safety incidents. They require review alongside the event timelines, bag, and logs. A passing verdict does not imply no MRM activity.

## Recorded differences and limits

- Traffic is unseeded. One pair does not establish a performance ranking or statistical significance.
- Startup includes model compilation and cache effects; do not interpret it as steady-state driving performance.
- Recording settings are checked separately below; the comparison engine does not enforce them.
- Recording-setting differences: `{}`.
- Reported patch inventory only in A: `[]`.
- Reported patch inventory only in B: `["launcher/autoware_launch/0002-driveguard-lidar-input.patch"]`.
- These inventories are metadata, not a diff of applied runtime files. Manually applied patches may be absent; retain operator context rather than rewriting original results.
- The LiDAR remap defaults to raw input without an override in baseline mode. Fault-mode wiring and actual suppression must be assessed from the fault evidence.
- Helper implementation/timestamp instrumentation may differ between recording sessions; executed helper copies and original request metadata are retained under `recording/`.
- Videos and bags remain in the external source archives, identified by SHA-256. No video or bag data is committed here.

## LiDAR fault observations

| Observation | A | B |
| --- | --- | --- |
| Reported dropped scans | 100 | 100 |
| Drop stamps within scheduled window | True | True |
| First-to-last dropped scan stamp span, s | 9.899993 | 9.899993 |
| Relay end logged | True | True |
| Scored time to stop, s | 0.02 | 3.55 |
| Scored distance after fault, m | 0.0 | 11.04 |
| Near-instant stop flag | True | False |

Counters and scan timestamps report actual suppression; the relay end log indicates it saw post-window data. Total forwarding is a whole-run count, not a post-fault rate measurement. These default bags omit raw/relayed LiDAR.

A near-zero stop time and distance can occur if the vehicle was already stopped or moving very slowly. It does not demonstrate braking from motion or faster fault detection. Inspect pre-fault velocity/video before making that claim. The configured 10-second stopping threshold is provisional, not a validated safety limit.

## Offline pre-fault velocity review

The original archive hashes were verified, bags decompressed to disposable local copies, and velocity samples decoded using their Header simulation timestamps (the same clock as fault scoring). No live recorder database was queried.

- A: Already at/below the scoring stop threshold for the sampled second before fault onset. Latest pre-fault speed 0.000000 m/s at -0.020000 s; [full review and samples](velocity-audit-a/review.md).
- B: Latest fresh pre-fault sample was above the scoring stop threshold. Latest pre-fault speed 4.090010 m/s at -0.020000 s; [full review and samples](velocity-audit-b/review.md).

**The numerical stop-latency difference is not a like-for-like braking comparison: a selected vehicle was already below the stop threshold before the fault.** Preserve the scored outcomes, but do not interpret this delta as a difference in fault-reaction capability.

## Selected recordings

- A: `recorded-a-lidar-001` / `20261116-045158_shinjuku_lidar_dropout`; source archive SHA-256 `2ac1c793ebf23831d83da8e6ebb8c20b74a707e3854218a08462c19d3d6fce36`.
- B: `recorded-b-lidar-001` / `20261116-050149_shinjuku_lidar_dropout`; source archive SHA-256 `80286f2964daf7d687c0d569fc67ddff698a733610720f4e40e8f568b5180fe4`.
