# Configuration A/B GPU evidence

The [nightly metric guide](nightly-metrics.md) defines the drive, stop, fault
timing, GNSS relay, Autoware fallback, wall-clock, and repeatability measurements.
The checked-in baseline and LiDAR scorecards document selected archived pairs.
The nightly scorecard selects the latest passing run for each variant from all
retained results, including runs outside this archive.

## Autoware A and B

Both configurations use the Autoware autonomy stack with DriveGuard's scenario
runner. A is the team's commit-pinned reference configuration. B is a second
configuration based on the older Autoware 1.8.0 release; the letters do not imply
that B is newer or performs better.

| Configuration | Autoware snapshot c200559 | Autoware 1.8.0 |
| --- | --- | --- |
| Top-level Autoware commit | `c2005594240cc60d7e143f4ddbbb5d266a8ee019` | `5b27e88e84683deb4afaf0aa917f80082a608871` |
| Source definition in `driveguard-env` | `pins.env` + `autoware.lock.repos` | `pins-b.env` + `autoware-b.lock.repos` |
| Release description | Reference snapshot identified by commit; no overall tag asserted | Autoware 1.8.0 |
| Declared Core ref | **1.9.0** (`f25f83c632c1984ec276c894c41857d4abc0dad8`) | `1.8.0` |
| Declared Universe ref | **0.52.1** (`02a589200c1af644ca4b4cb3ed98695b4b62118b`) | `0.51.0` |
| Declared Launch ref | **0.52.0** (`f942598d44b5769353167c76b784323d5c14c8c7`) | `0.51.0` |

Core contains foundational autonomy packages, Universe supplies additional
perception/planning/control packages, and Launch assembles the stack for the
vehicle/sensor configuration. Their release numbers are independent. An overall
release number is not asserted for A; its component commit refs are authoritative.
Their release tags were verified against official upstream refs on 2026-11-16;
A's top-level commit had no exact matching tag. The lookup receipt is in
`driveguard-env/docs/autoware-1.8.0/verification/source-versions.txt`.

The selected runs use ROS 2 Humble, AWSIM v2.0.1 Lightweight, the same pinned
Shinjuku map asset, and CenterPoint model revision v3.0. A and B were executed in
separate containers. Component refs above come from the associated environment
lockfiles; run metadata verifies the top-level source commit. Applied patches
and A's manual runtime edit are covered in [operator notes](operator-notes.md)
and the pair-specific review notes. These descriptions are generated in future
scorecards from the recorded identity by the comparison code.

## Baseline

The selected completed recordings are A `recorded-a-full-003` and B
`recorded-b-full-001`. Both have passing scenario verdicts and complete recording
status. Their baseline comparison passed the existing engine's equivalence
checks.

- [Generated scorecard](baseline/comparison.md)
- [Additional evidence review and caveats](baseline/review.md)
- [Machine-readable comparison](baseline/comparison.json)
- [Source/extracted-file checksums](baseline/provenance.json)
- [Reproduction commands and preparation script](../../driveguard_config_compare/README.md)

| Metric | Autoware snapshot c200559 | Autoware 1.8.0 | Difference (B - A) |
| --- | --- | --- | --- |
| Driving time, simulated seconds | 157.23 | 173.40 | +16.17 |
| Distance traveled, m | 415.62 | 415.60 | -0.02 |
| Maximum speed, m/s | 4.37 | 4.25 | -0.12 |
| Final goal distance, m | 0.78 | 0.81 | +0.03 |

Differences are descriptive: a positive value does not necessarily mean worse.

This is one unseeded-traffic pair, not a performance ranking. The review notes
record a patch inventory discrepancy, startup/cache effects, and 18 versus 16 recorded
MRM state transitions. Transition counts include startup/recovery; they are not
counts of distinct incidents. A's remap was applied manually before the replacement
baseline; see [operator patch context](operator-notes.md). The unchanged inventory
does not fully describe the applied runtime source. Review these notes together
with the scorecard.

The selected results, scenarios, logs, and recording metadata are included here.
Large videos and ROS bags remain in the external archives identified by SHA-256.
The preparation script verifies the downloads and copies evidence bytes without
executing archived code. It does not commit or push.

## LiDAR dropout

The selected recordings are `recorded-a-lidar-001` and `recorded-b-lidar-001`.
Both are complete, passing launch-mode runs and meet engine equivalence checks.

- [LiDAR scorecard](lidar-dropout/comparison.md)
- [Fault observations and interpretation limits](lidar-dropout/review.md)
- [LiDAR source/extracted-file checksums](lidar-dropout/provenance.json)
- [A pre-fault velocity audit](lidar-dropout/velocity-audits/autoware-snapshot-c200559/review.md)
- [B pre-fault velocity audit](lidar-dropout/velocity-audits/autoware-1.8.0/review.md)

| Observation | Autoware snapshot c200559 | Autoware 1.8.0 |
| --- | --- | --- |
| Reported suppressed scans | 100 | 100 |
| Configured dropout duration | 10 s | 10 s |
| Scored time to stop | 0.02 s | 3.55 s |
| Scored distance after fault | 0.00 m | 11.04 m |
| Goal distance at end | 0.83 m | 0.82 m |

Both logs report fault start/end, and reported dropped scan timestamps fall
within the planned intervals. Forwarding totals are whole-run counters, not a
post-fault rate trace. The default bags omit raw/relayed LiDAR.

**The offline velocity review confirms A was already stopped before the fault:**
30 recorded samples in the preceding second were all 0 m/s. Its latest sample
was about 0.02 s before fault onset. B's latest pre-fault sample was 4.09 m/s,
also about 0.02 s before onset. The analysis uses Header simulation timestamps
and the same longitudinal-speed definition as the runner, not bag wall time.

Consequently A's 0.02-second/zero-distance score does not demonstrate braking
in response to LiDAR loss. The numerical +3.53-second stop-time difference is
not a like-for-like reaction-performance comparison. Original scores and PASS
verdicts are retained; the configured 10-second threshold is provisional. To
demonstrate A's stopping response from motion, obtain another A trial with
verified nonzero pre-fault velocity, preserving this trial and its limitation.
Traffic remains unseeded; do not select outcomes based on the best stop time.

## Historical baseline

The [earlier baseline comparison](historical/baseline-before-lidar-patch/comparison.md), using
`recorded-a-full-002` before A's manual remap edit, retains its original measured
values and JSON; descriptive Markdown formatting is refreshed. The
replacement pair above is the selected baseline evidence for 4.3.

## Evidence layout

The comparison folders contain generated reports and provenance. Original run
files and recording metadata are retained once under
`run-evidence/<build>/<scenario>/<original-run-id>/`. Reports identify builds as
`autoware-snapshot-c200559` and `autoware-1.8.0`. Original launch profile names and
run identifiers remain in source metadata.

Videos, bag data and helper snapshots are retained in the verified external
archives. Provenance lists archive hashes, retained-file hashes and archived
helper hashes. The original self-contained evidence was committed at `039aba8`.
The historical report shares the selected B baseline evidence.
