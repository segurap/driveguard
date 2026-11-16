# Baseline evidence review

See [comparison.md](comparison.md) for the generated scorecard and [provenance.json](provenance.json) for archive and extracted-file checksums.

Both inputs are valid scored launch-mode runs, with verified profile identities. The comparison engine checks semantic scenario equality, simulator/map pins, fault configuration, and distinct stack identities.

## Software under test

- **Autoware A:** A: reference team configuration. Pinned reference snapshot: Core 1.9.0, Universe 0.52.1, Launch 0.52.0; no overall release tag asserted; top-level commit `c2005594240cc60d7e143f4ddbbb5d266a8ee019`.
- **Autoware B:** B: second configuration, based on an older Autoware release. Autoware 1.8.0; top-level commit `5b27e88e84683deb4afaf0aa917f80082a608871`.
The scorecard lists declared Core, Universe, and Launch lockfile refs. These describe two source configurations of the same Autoware stack; the run verifies top-level identity, not every installed component or manual edit.

## Additional observations

| Observation | A | B |
| --- | --- | --- |
| Recorded MRM state transitions | 54 | 16 |
| Startup to engagement, wall seconds | 1005 | 200 |
| Traffic-light readiness wait, wall seconds | 766 | 4 |
| Driving interval, wall seconds | 165 | 167 |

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

## Selected recordings

- A: `recorded-a-full-002` / `20261116-023108_shinjuku_spawn_to_lanelet136`; source archive SHA-256 `585d67cb8dcac3f52e1a12cee78f7d734c3eb7b0b5535427467a2a96500b68f1`.
- B: `recorded-b-full-001` / `20261116-042116_shinjuku_spawn_to_lanelet136`; source archive SHA-256 `26eec14ce84c955e94bf6d6ce0bfe125bfa8da48f06adaaa0d32e8dc5e05f09f`.
