# DriveGuard Task 4.7 Qualification Evidence

**Partial qualification.** All four GitHub checks passed on candidate `40b1f72`. A live AWSIM abort run remains open. The Task 4.6 GPU smoke result supports normal driving on Autoware B. [Draft PR #11 checks](https://github.com/segurap/driveguard/pull/11/checks)

## What passed

| Check | Result |
|---|---|
| Unit tests | GitHub CI passed 123 tests, including nine evidence-validator tests. [Unit checks](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) |
| FakeAutoware | GitHub CI passed the simulation harness checks, including readiness, fault cleanup, and operator abort outcomes. [FakeAutoware job](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) |
| Installed ROS 2 commands | A clean build verified report export and its error paths. A separate clean build verified the no-active-run response from `abort_run`. [Report log](evidence/task-4.7/uc05-installed-report-errors.log) · [Abort log](evidence/task-4.7/uc03-installed-abort-467cbde3-987b-4c4e-a277-6d46479c9b39.log) |
| Simulation evidence | The hosted gate checked four standalone runs and the comparison collection, including five nested runs and three comparisons. It returned 0 with no errors and 11 warnings. [Evidence job](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) |

The [standalone smoke result](../results/20261122-155530_shinjuku_spawn_to_lanelet136/result.json) came from the Task 4.6 Runpod L40S run built from the source archive at `d6e936e`. The archive established the runner revision because the saved result has `versions.driveguard: null`. The [selected A/B baseline](../results/driveguard_config_compare/baseline/comparison.md) and [fault comparison](../results/driveguard_config_compare/lidar-dropout/comparison.md) have their own run provenance.

## Reproduce the checks

Run these commands from the checkout root. Install the development dependencies for unit and evidence checks. Run the FakeAutoware suite in the ROS 2 Humble environment with the Autoware message packages available, as configured in the repository’s GitHub workflows.

```bash
python3 -m pip install -r requirements-dev.txt
bash ci/test.sh --unit-only
bash ci/verify_evidence.sh
bash ci/test.sh --fake-stack-only
```

The evidence check should show five nested runs, three comparisons, and the retained historical warning. The [GitHub evidence job](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) confirmed those counts with zero errors and eleven warnings.

## Historical setup crash

Autoware’s pose-instability detector threw an exception during setup in run `20261116-023108_shinjuku_spawn_to_lanelet136`. Only the [historical comparison](../results/driveguard_config_compare/historical/baseline-before-lidar-patch/comparison.md) uses that run. The selected baseline uses a later recording.

The [collection validator](../driveguard_config_compare/evidence_gate.py) reports the known crash at `autoware.log:1255` as a warning only when the archived path, exact finding, and log SHA-256 match. The archive stays available for integrity checks and is excluded from passing qualification evidence. A changed log, an additional error, or a reference from another report fails validation.

## What remains open

- **UC-03 live abort.** Build the candidate in a pinned [AWSIM and Autoware environment](driveguard_config_compare/gpu-runbook.md). Confirm the stop service, request an abort while vehicle speed is above the configured stopped threshold, and retain the observed speed, request acknowledgment, logs, and `result.json`. The local AWSIM attempt stopped at simulator readiness before Autoware started. [Local startup log](evidence/task-4.7/uc03-live-a-11dccbca-590c-4143-a505-887b4a991e5e/live.log)
- **Qualification criteria.** The existing A/B evidence uses unseeded traffic. The five-run repeatability check and CI-triggered GPU smoke evidence remain unverified. The recorded launch adjustments and gaps in detection or response timestamps limit the claims that can be made from the saved fault runs.

## Local build and run artifacts

The saved logs record the [installed single-run report checks](evidence/task-4.7/uc05-installed-report-errors.log), the [installed abort check](evidence/task-4.7/uc03-installed-abort-467cbde3-987b-4c4e-a277-6d46479c9b39.log), and the [failed local AWSIM startup](evidence/task-4.7/uc03-live-a-11dccbca-590c-4143-a505-887b4a991e5e/live.log). The [generated single-run report](evidence/task-4.7/uc05-single-run-report/run-report.md) shows the output for the saved smoke run. Workspace-specific paths and trailing whitespace were removed in the shared copies. The original logs remain in the local workspace.

After building the package and sourcing the ROS 2 overlay, use a fresh output directory and a run ID with no active runner:

```bash
run=results/20261122-155530_shinjuku_spawn_to_lanelet136
report_dir=$(mktemp -d)
ros2 run driveguard_scenario_runner report_run "$run" --output-dir "$report_dir"
ROS_LOCALHOST_ONLY=1 ros2 run driveguard_scenario_runner abort_run "no-active-run-$(date +%s)"
```

The report export should return 0. The abort command should report no active run and return 2.

## UC-01 Configure a test scenario

Requirements FR-01 through FR-04.

| Flow | Expected behavior | Observed evidence | Status |
|---|---|---|---|
| Main | Load and validate the route, criteria, stack, and optional fault. Store the resolved scenario. | The installed scenario and profiles are present. The 4.6 B smoke run used the selected profile and retained its scenario. The saved fault scenarios show the optional fault settings. [Package setup](../driveguard_scenario_runner/setup.py) · [Scenario snapshot](../results/20261122-155530_shinjuku_spawn_to_lanelet136/scenario.yaml) | **Verified** for CLI-based selection and run snapshot. |
| A1 Invalid or missing values | Identify the affected fields and prevent execution. | The scenario and profile tests reject invalid or missing values. [Hosted unit checks](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) | **Verified at the configuration loader level** |
| A2 Unsupported configuration or interface | Reject the selection and identify supported options. | Tests cover unknown profiles, invalid relay wiring, and incompatible ROS 2 quality-of-service settings. [Hosted unit checks](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) · [Hosted ROS 2 checks](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) | **Verified at the unit-test level** |


## UC-02 Execute a test scenario

Requirements FR-02 through FR-09, FR-11, and FR-12.

| Flow | Expected behavior | Observed evidence | Status |
|---|---|---|---|
| Main | Check readiness, create a run ID, drive and observe, apply and remove scheduled faults where configured, then evaluate and save results. | The 4.6 B smoke log shows readiness, engagement, shutdown, and saved verdict. The earlier LiDAR and GNSS runs record fault activation and removal. [B smoke result](../results/20261122-155530_shinjuku_spawn_to_lanelet136/result.json) · [LiDAR observations](../results/driveguard_config_compare/lidar-dropout/review.md) · [GNSS runs](https://github.com/segurap/driveguard/pull/5) | **Partial** for the candidate. The live baseline is verified on `d6e936e`, and live fault evidence comes from earlier revisions. |
| A1 Baseline selected | Drive without activating a fault. | The 4.6 B smoke run passed with `fault: null`. The standalone run also passed a local run of PR #8’s evidence validator. [Standalone result](../results/20261122-155530_shinjuku_spawn_to_lanelet136/result.json) · [Hosted evidence check](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) | **Verified** |
| A2 Readiness fails | Prevent engagement and report the failed prerequisite. | FakeAutoware engaged after a fresh post-route signal. A missing signal and a retained pre-route signal blocked engagement and produced a readiness error. [Hosted FakeAutoware checks](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) | **Verified for traffic-light readiness with FakeAutoware** |
| A3 Fault activation fails | Record the error and reject the intended fault test. | The runner has missed-fault and incomplete-fault tests. These cases are included in the passing hosted checks. [Hosted unit checks](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) [Runner unit tests](../driveguard_scenario_runner/test/test_runner_fault_scoring_unit.py) | **Partial** |
| A4 Run times out | End the run and evaluate the available evidence. | The runner returns 1 and saves the `fail_timeout` verdict, reason, and maximum speed. The regression passed on `d901ed0`. [Hosted FakeAutoware job](https://github.com/segurap/driveguard/actions/runs/45252408163/job/137965234148) | **Verified with FakeAutoware** |
| A5 Required evidence unavailable | Mark affected metrics unavailable and reject the run as invalid. | The LiDAR unit tests cover a missing velocity timestamp. The complete result and metric handling still need a focused check. [Runner unit tests](../driveguard_scenario_runner/test/test_runner_fault_scoring_unit.py) | **Partial** |
| A6 Operator aborts | Execute the UC-03 flow. | See UC-03 below. | **Partial** |
| A7 Result storage fails | Report the failure without confirming successful storage. | A local FakeAutoware test blocked the output path. The runner returned 2, reported the error, performed simulator cleanup, and preserved the scenario without leaving a partial result file. [Runner integration test](../driveguard_scenario_runner/test/test_runner_fake_stack.py) | **Verified locally with FakeAutoware. Hosted rerun pending.** |


## UC-03 Abort an active test

Requirements FR-07 through FR-10 and FR-12.

| Flow | Expected behavior | Observed evidence | Status |
|---|---|---|---|
| Main | Record the abort, deactivate the fault, request a stop, and save the observed outcome. | FakeAutoware confirmed a stop after an abort and verified that an active GNSS fault ended before the stop request. A live AWSIM abort remains open. [Hosted FakeAutoware checks](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) | **Partial** |
| A1 Stop interface unavailable | Report that the stop request could not be sent. | FakeAutoware verified the unavailable-interface outcome. [Hosted FakeAutoware checks](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) | **Verified with FakeAutoware** |
| A2 Vehicle does not stop | Record the timeout if the vehicle fails to stop. | FakeAutoware verified the timeout outcome. [Hosted FakeAutoware checks](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) | **Verified with FakeAutoware** |
| A3 No test active | Report that there is no active test to abort. | The installed ROS 2 command reported no active run and returned exit code 2. [Build and verification log](evidence/task-4.7/uc03-installed-abort-467cbde3-987b-4c4e-a277-6d46479c9b39.log) | **Verified locally** |


## UC-04 Compare Autoware configurations

Requirements FR-03, FR-11, FR-12, and FR-13.

| Flow | Expected behavior | Observed evidence | Status |
|---|---|---|---|
| Main | Check equivalence and present metrics, verdicts, and stack identity. | The `d6e936e` installed export marked the pair comparable. Both verdicts were `pass` and all selected metrics matched. [Installed scorecard](../results/driveguard_config_compare/baseline/comparison.md) | **Verified** |
| A1 Conditions differ | Flag the mismatch and block the metric comparison. | The passing comparator suite covers differences in scenario, simulator pins, and fault parameters. [Tests](../driveguard_scenario_runner/test/test_compare.py) · [Reported results](https://github.com/segurap/driveguard/pull/7#issuecomment-7077491796) | **Verified** |
| A2 Runs invalid or aborted | Display the verdict and omit metric comparison. | The comparator treats both verdicts as invalid for metric comparison. The hosted regression covers the `error` case. [Comparator](../driveguard_scenario_runner/driveguard_scenario_runner/compare.py) · [Hosted unit checks](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) | **Verified in CI for the error case** |
| A3 One result missing | Identify the missing result needed for comparison. | The comparator suite includes a missing-result file case. [Tests](../driveguard_scenario_runner/test/test_compare.py) · [Reported results](https://github.com/segurap/driveguard/pull/7#issuecomment-7077491796) | **Verified** |


## UC-05 View and export results

Requirements FR-11 through FR-14.

| Flow | Expected behavior | Observed evidence | Status |
|---|---|---|---|
| Main | View a run or comparison and export a report. | The installed commands exported an individual report with units and the A/B comparison. [Single-run report](evidence/task-4.7/uc05-single-run-report/run-report.md) · [A/B report](../results/driveguard_config_compare/baseline/comparison.md) | **Verified** |
| A1 No matching results | Explain that the selected run is unavailable. | The installed command reported the missing result and returned 2. [Installed report log](evidence/task-4.7/uc05-installed-report-errors.log) | **Verified** |
| A2 Metrics unavailable | Identify unavailable metrics and explain the gap. | The updated reports explain unavailable metrics. The regression suite covers both the comparison and the individual report. [Comparison tests](../driveguard_scenario_runner/test/test_compare.py) · [Single-run tests](../driveguard_scenario_runner/test/test_report.py) | **Verified with synthetic records** |
| A3 Export fails | Report the issue and preserve the saved input. | The installed single-run report returned 2 when the destination was blocked and preserved the input checksum. [Installed report log](evidence/task-4.7/uc05-installed-report-errors.log) | **Verified for single-run export** |


## Qualification criteria assessment

The Phase 2 requirements define the targets. Earlier run evidence is credited to the revisions listed above.

| Criterion | Expected | Observed evidence | Status and next check |
|---|---|---|---|
| **NFR-002 Non-invasive fault injection** | Demonstrate all three fault types on the pinned reference environment without AWSIM or Autoware source changes. | Recorded runs demonstrate LiDAR dropout, GNSS loss, and GNSS delay. The evidence also documents Autoware launch remaps and a manual runtime edit for A. [Fault design](fault-injection-design.md) · [Operator patch notes](../results/driveguard_config_compare/operator-notes.md) | **Partial.** Confirm how the team interprets the source-change criterion for Autoware launch configuration and record which remaps were applied. |
| **NFR-003 Independent evaluation** | Trace primary metrics to AWSIM observations and label Autoware diagnostics separately. | The runner subscribes to AWSIM-published velocity and uses AWSIM GNSS pose as a position proxy. The design identifies limits to that proxy. A collision-state metric was not identified in the selected baseline scorecard or 4.6 result. [AWSIM observations](../driveguard_scenario_runner/driveguard_scenario_runner/awsim.py) · [4.6 result](../results/20261122-155530_shinjuku_spawn_to_lanelet136/result.json) | **Partial.** Trace route completion and fault scoring to their exact inputs and document collision-state availability. |
| **NFR-004 Repeatability** | Five matched runs with the same seed, consistent verdicts, and a provisional 5% continuous-metric tolerance. | No qualifying five-run set was found. The recorded A/B comparison uses different stacks and unseeded traffic. [Baseline review](../results/driveguard_config_compare/README.md#baseline) | **Open.** Confirm seed control in the pinned AWSIM environment and agree how to measure the 5% tolerance before collecting a repeat set. |
| **NFR-006 Timing accuracy** | Record requested injection, actual injection, detection, and response on a consistent clock. Initial injection error target is at most 100 ms. | The four fault results support the first-effect calculations below. Explicit detection timestamps were not identified, and response evidence is limited to the scenario’s available scoring. [Fault evidence contract](fault-injection-design.md#scoring-and-evidence) | **Partial.** Confirm the accepted definition of actual injection and what detection and response observations each fault scenario can supply. |
| **NFR-007 Traceability** | Record the runner revision, environment, stack, map, model, scenario, fault, seed, timestamps, and outcome. | The 4.3 provenance identifies the runner and source archives. The 4.6 archive establishes `d6e936e` externally because its result has `versions.driveguard: null`. A controlled seed is not established for these runs. [Baseline provenance](../results/driveguard_config_compare/baseline/provenance.json) · [4.6 verification record](https://github.com/segurap/driveguard/blob/f143190/scripts/packaging/README.md#verification-record) | **Partial.** Check the required fields per run and retain explicit gaps. Use the pinned archive record as supporting provenance for the 4.6 run. |
| **NFR-011 CI reliability** | Confirm the PR build and checks, and a successful main or scheduled GPU smoke run. | All four checks passed on PR #11 at `40b1f72`. The Task 4.6 GPU run was manual. [PR checks](https://github.com/segurap/driveguard/pull/11/checks) · [Smoke result](../results/20261122-155530_shinjuku_spawn_to_lanelet136/result.json) | **Partial.** A nightly matrix or CI-triggered GPU smoke result is still missing. |
| **NFR-015 Result integrity** | Accept complete evidence and reject incomplete evidence. | GitHub CI passed the collection-validator tests and checked the standalone and nested evidence without errors. The archived setup crash remains visible as a warning. [GitHub evidence job](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) | **Verified for the submitted evidence and tested rejection cases.** |

### Timing measured in the saved fault runs

First-effect lag is `first observed effect simulation time − planned window start simulation time`. Removal lag uses the reported removal time and planned window end. First-effect lag includes waiting for the next message, so use it as an observed timing measurement while confirming how to apply the injection-error target.

| Run | First effect after planned start | Recorded removal after planned end |
|---|---:|---:|
| [GNSS loss](../results/20261112-024229_shinjuku_gnss_loss/result.json) | 520.404 ms | 0.397 ms |
| [GNSS delay](../results/20261112-035558_shinjuku_gnss_delay/result.json) | 519.978 ms | 19.972 ms |
| [Autoware A LiDAR dropout](../results/driveguard_config_compare/run-evidence/autoware-snapshot-c200559/lidar-dropout/20261116-045158_shinjuku_lidar_dropout/result.json) | 19.979 ms | No removal timestamp in result JSON |
| [Autoware B LiDAR dropout](../results/driveguard_config_compare/run-evidence/autoware-1.8.0/lidar-dropout/20261116-050149_shinjuku_lidar_dropout/result.json) | 52.220 ms | No removal timestamp in result JSON |

With first observed effect as the measurement, the LiDAR results are within 100 ms and both GNSS results exceed it. The LiDAR review confirms relay-end log events. Configuration A was already stationary at fault onset, so its scored stop time cannot establish a braking response. [LiDAR review](../results/driveguard_config_compare/lidar-dropout/review.md)
