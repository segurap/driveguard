# Baseline evidence review

See the [drive and route metric definitions](../nightly-metrics.md#drive-and-route)
and [wall-clock execution metrics](../nightly-metrics.md#wall-clock-execution)
for the sources and units used in the nightly summary.

See [comparison.md](comparison.md) for the generated scorecard and [provenance.json](provenance.json) for archive and extracted-file checksums.

Both inputs are valid scored launch-mode runs, with verified profile identities. The comparison engine checks semantic scenario equality, simulator/map pins, fault configuration, and distinct stack identities.

## Software under test

- **autoware-snapshot-c200559:** Reference team configuration. Pinned reference snapshot: Core 1.9.0, Universe 0.52.1, Launch 0.52.0; no overall release tag asserted; top-level commit `c2005594240cc60d7e143f4ddbbb5d266a8ee019`.
- **autoware-1.8.0:** Second configuration, based on an older Autoware release. Autoware 1.8.0; top-level commit `5b27e88e84683deb4afaf0aa917f80082a608871`.
The scorecard lists declared Core, Universe, and Launch lockfile refs. These describe two source configurations of the same Autoware stack; the run verifies top-level identity, not every installed component or manual edit.

## Additional observations

| Observation | autoware-snapshot-c200559 | autoware-1.8.0 |
| --- | --- | --- |
| Recorded MRM state transitions | 18 | 16 |
| Startup to engagement, wall seconds | 235 | 200 |
| Traffic-light readiness wait, wall seconds | 5 | 4 |
| Driving interval, wall seconds | 148 | 167 |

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
- Helper implementation/timestamp instrumentation may differ between recording sessions; original request metadata is retained with each shared run. Executed helper snapshots remain in the source archives and their hashes are listed in provenance.
- Videos and bags remain in the external source archives, identified by SHA-256. No video or bag data is committed here.

## Selected recordings

- autoware-snapshot-c200559: `recorded-a-full-003` / `20261116-055539_shinjuku_spawn_to_lanelet136`; source archive SHA-256 `b1ee01e5b66b75355f9279f550352c3a681ea05d39e0b1c48da92c477f584e79`.
- autoware-1.8.0: `recorded-b-full-001` / `20261116-042116_shinjuku_spawn_to_lanelet136`; source archive SHA-256 `26eec14ce84c955e94bf6d6ce0bfe125bfa8da48f06adaaa0d32e8dc5e05f09f`.
