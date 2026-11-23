# DriveGuard Task 4.7 Qualification Evidence

**Partial qualification.** Local regression and evidence checks passed on the changes now recorded through `9d7cca9`. GitHub CI and a live AWSIM abort run remain open. The Task 4.6 GPU smoke result supports normal driving on Autoware B.

## What passed

| Check | Result |
|---|---|
| Unit tests | 123 passed, including nine collection-validator tests. This run preceded the traffic-light subscription lifetime fix. |
| FakeAutoware | All 25 cases passed after the subscription fix. The suite checks readiness, normal driving, fault cleanup, and operator abort outcomes. |
| Installed ROS 2 commands | A clean build verified single-run report export and its error paths. The comparator reproduced all four saved baseline metric rows. A separate clean build verified that `abort_run` reports a missing active run and returns 2. |
| Simulation evidence | The candidate validator checked four standalone runs plus the comparison collection, including five nested runs and three comparisons. It returned 0 with no errors and 11 warnings. |

The [standalone smoke result](../results/20261122-155530_shinjuku_spawn_to_lanelet136/result.json) came from the Task 4.6 Runpod L40S run built from the source archive at `d6e936e`. The archive established the runner revision because the saved result has `versions.driveguard: null`. The [selected A/B baseline](../results/driveguard_config_compare/baseline/comparison.md) and [fault comparison](../results/driveguard_config_compare/lidar-dropout/comparison.md) have their own run provenance.

## Reproduce the checks

Run these commands from the checkout root. Install the development dependencies for unit and evidence checks. Run the FakeAutoware suite in the ROS 2 Humble environment with the Autoware message packages available, as configured in the repository’s GitHub workflows.

```bash
python3 -m pip install -r requirements-dev.txt
bash ci/test.sh --unit-only
bash ci/verify_evidence.sh
bash ci/test.sh --fake-stack-only
```

The evidence check should show five nested runs, three comparisons, and the retained historical warning. Run the same checks in [GitHub CI](../.github/workflows/pr-quality.yml) to verify the published revision.

## Historical setup crash

Autoware’s pose-instability detector threw an exception during setup in run `20261116-023108_shinjuku_spawn_to_lanelet136`. Only the [historical comparison](../results/driveguard_config_compare/historical/baseline-before-lidar-patch/comparison.md) uses that run. The selected baseline uses a later recording.

The [collection validator](../driveguard_config_compare/evidence_gate.py) reports the known crash at `autoware.log:1255` as a warning only when the archived path, exact finding, and log SHA-256 match. The archive stays available for integrity checks and is excluded from passing qualification evidence. A changed log, an additional error, or a reference from another report fails validation.

## What remains open

- **UC-03 live abort.** Build the candidate in a pinned [AWSIM and Autoware environment](driveguard_config_compare/gpu-runbook.md). Confirm the stop service, request an abort while vehicle speed is above the configured stopped threshold, and retain the observed speed, request acknowledgment, logs, and `result.json`. The local AWSIM attempt stopped at simulator readiness before Autoware started.
- **Qualification criteria.** The existing A/B evidence uses unseeded traffic. The five-run repeatability check and CI-triggered GPU smoke evidence remain unverified. The recorded launch adjustments and gaps in detection or response timestamps limit the claims that can be made from the saved fault runs.
