# DriveGuard Task 4.7 Qualification Evidence

**Partial qualification.** All four GitHub checks passed on candidate `c26be66`. Live UC-03 passed on pinned Autoware B at `735093f`. The verified [result](../results/20261123-215617_shinjuku_spawn_to_lanelet136/result.json) and [live verifier log](../results/20261123-215617_shinjuku_spawn_to_lanelet136/logs/live.log) document the run. Autoware B satisfies the agreed single-profile live UC-03 scope. Autoware A live coverage is deferred because of the reported ECR image pull rate limit. The Task 4.6 GPU smoke result supports normal driving on Autoware B. [Draft PR #11 checks](https://github.com/segurap/driveguard/pull/11/checks)

## What passed

| Check | Result |
|---|---|
| Unit tests | GitHub CI passed 123 tests, including nine evidence-validator tests. [Unit checks](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) |
| FakeAutoware | GitHub CI passed the simulation harness checks, including readiness, fault cleanup, and operator abort outcomes. [FakeAutoware job](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) |
| Installed ROS 2 commands | A clean build verified report export and its error paths. A separate clean build verified the no-active-run response from `abort_run`. [Report log](evidence/task-4.7/uc05-installed-report-errors.log) · [Abort log](evidence/task-4.7/uc03-installed-abort-467cbde3-987b-4c4e-a277-6d46479c9b39.log) |
| Simulation evidence | The hosted gate checked four standalone runs and the comparison collection, including five nested runs and three comparisons. It returned 0 with no errors and 11 warnings. [Evidence job](https://github.com/segurap/driveguard/actions/runs/45234299708/job/137901800819) |

The [standalone smoke result](../results/20261122-155530_shinjuku_spawn_to_lanelet136/result.json) came from the Task 4.6 Runpod L40S run built from the source archive at `d6e936e`. The archive established the runner revision because the saved result has `versions.driveguard: null`. The [selected A/B baseline](../results/driveguard_config_compare/baseline/comparison.md) and [fault comparison](../results/driveguard_config_compare/lidar-dropout/comparison.md) have their own run provenance.

## Reproduce the checks

Run the PowerShell blocks from the Git checkout root. All three checks use saved results or FakeAutoware and run without a GPU.

### Windows unit tests and evidence gate

Use Python 3.10 or newer with the dependencies in `requirements-dev.txt` installed.

```powershell
# Run the same unit-test selection as the fast CI workflow.
$repo = (Get-Location).Path
$package = Join-Path $repo 'driveguard_scenario_runner'
$tests = Join-Path $package 'test'
$oldPath = $env:PYTHONPATH
$oldEncoding = $env:PYTHONIOENCODING
try {
    $env:PYTHONPATH = "$package;$tests;$repo"
    $env:PYTHONIOENCODING = 'utf-8'
    python -m pytest -p no:cacheprovider $tests driveguard_config_compare/tests/test_evidence_gate.py "--ignore=$tests/test_runner_fake_stack.py" "--ignore=$tests/test_faults.py" "--ignore=$tests/test_scheduled_relay_unit.py"
    if ($LASTEXITCODE -ne 0) { throw 'Unit tests failed.' }

    # Validate both standalone and nested runs using the checkout's CI gate.
    python ci/verify_pr_evidence.py --results-dir results
    if ($LASTEXITCODE -ne 0) { throw 'Evidence verification failed.' }
} finally {
    $env:PYTHONPATH = $oldPath
    $env:PYTHONIOENCODING = $oldEncoding
}
```

The checkout-root run passed 124 unit tests. The gate checked five nested runs and three comparisons, with zero errors and eleven warnings, including the historical setup crash. [GitHub evidence job](https://github.com/segurap/driveguard/actions/runs/45262687415/job/138001336342)

### FakeAutoware in WSL Docker

Use Ubuntu 22.04 WSL and a Docker image with ROS 2 Humble, pytest, and the Autoware messages in the [FakeAutoware workflow](../.github/workflows/fake-stack.yml). The example uses the project's local `driveguard-dev:latest` image. Set `$env:DRIVEGUARD_ROS_IMAGE` to another compatible image if needed.

```powershell
$image = $env:DRIVEGUARD_ROS_IMAGE
if (-not $image) { $image = 'driveguard-dev:latest' }
wsl -d Ubuntu-22.04 --exec bash -lc 'docker run --rm --pull never --network none -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/repo:ro" --entrypoint bash "$1" /repo/ci/test.sh --fake-stack-only' _ $image
if ($LASTEXITCODE -ne 0) { throw 'FakeAutoware tests failed.' }
```

The checkout-root run passed 36 tests, including the missing LiDAR timing case and the relay and fault tests. Pytest 6.2.5 reported warnings about the `pythonpath` option and cache writes on the read-only mount. [Hosted FakeAutoware job for the previous revision](https://github.com/segurap/driveguard/actions/runs/45262673907/job/138001292737)

## Historical setup crash

Autoware’s pose-instability detector threw an exception during setup in run `20261116-023108_shinjuku_spawn_to_lanelet136`. Only the [historical comparison](../results/driveguard_config_compare/historical/baseline-before-lidar-patch/comparison.md) uses that run. The selected baseline uses a later recording.

The [collection validator](../driveguard_config_compare/evidence_gate.py) reports the known crash at `autoware.log:1255` as a warning only when the archived path, exact finding, and log SHA-256 match. The archive stays available for integrity checks and is excluded from passing qualification evidence. A changed log, an additional error, or a reference from another report fails validation.

## What remains open

- **UC-03 evidence review.** Review the [Autoware B result](../results/20261123-215617_shinjuku_spawn_to_lanelet136/result.json) and [live verifier log](../results/20261123-215617_shinjuku_spawn_to_lanelet136/logs/live.log).
- **Qualification criteria.** The existing A/B evidence uses unseeded traffic. The five-run repeatability check and CI-triggered GPU smoke evidence remain unverified. The recorded launch adjustments and gaps in detection or response timestamps limit the claims that can be made from the saved fault runs.

| Pending check | Evidence needed to close it |
|---|---|
| UC-02 live execution | The saved fault runs come from earlier revisions. Collect a pinned candidate fault run if claiming live fault behavior for this revision. |
| NFR-002 launch changes | Review the documented manual LiDAR launch edit on profile A and the packaged remap on B against the source-change criterion. Record which launch changes are acceptable for qualification. [Operator notes](../results/driveguard_config_compare/operator-notes.md) |
| NFR-003 independent evaluation | Establish an independent arrival or collision observation if required for sign-off. The current measurements and their dependencies are listed in the criteria assessment below. |
| NFR-004 repeatability and NFR-007 traceability | Confirm the pinned AWSIM environment exposes a controllable traffic seed. If it does, record the seed and environment pins for five matched runs and compare the verdicts and metrics. Keep repeatability open if seed control cannot be established. |
| NFR-006 timing | Agree which recorded event counts as actual injection. Collect detection and response timestamps on the same clock. The first-effect measurements below preserve the observed timings. |
| NFR-011 scheduled GPU checks | Link a passing GPU smoke or nightly CI job and its artifacts. The current fast and FakeAutoware workflows exercise the software without a live GPU run. |

## Local build and run artifacts

The saved logs record the [installed single-run report checks](evidence/task-4.7/uc05-installed-report-errors.log), the [installed abort check](evidence/task-4.7/uc03-installed-abort-467cbde3-987b-4c4e-a277-6d46479c9b39.log), and the [failed local AWSIM startup](evidence/task-4.7/uc03-live-a-11dccbca-590c-4143-a505-887b4a991e5e/live.log). The [generated single-run report](evidence/task-4.7/uc05-single-run-report/run-report.md) shows the output for the saved smoke run. Workspace-specific paths and trailing whitespace were removed in the shared copies. The original logs remain in the local workspace.

### Installed commands in WSL

Use Ubuntu 22.04 WSL with ROS 2 Humble, `colcon`, and `std_srvs`. The block builds in a fresh temporary workspace and checks the saved smoke result.

```powershell
$script = @'
set -eo pipefail
source /opt/ros/humble/setup.bash
export COLCON_WS
COLCON_WS=$(mktemp -d)
bash ci/build.sh
source "$COLCON_WS/install/setup.bash"
test "$(ros2 pkg prefix driveguard_scenario_runner)" = "$COLCON_WS/install/driveguard_scenario_runner"

run=results/20261122-155530_shinjuku_spawn_to_lanelet136
sha256sum "$run/result.json" > "$COLCON_WS/result.sha256"
ros2 run driveguard_scenario_runner report_run "$run" --output-dir "$COLCON_WS/report" > "$COLCON_WS/report.stdout"
cmp "$COLCON_WS/report.stdout" "$COLCON_WS/report/run-report.md"

code=0
ROS_LOCALHOST_ONLY=1 ros2 run driveguard_scenario_runner abort_run "no-active-run-$(cat /proc/sys/kernel/random/uuid)" > "$COLCON_WS/abort.log" 2>&1 || code=$?
cat "$COLCON_WS/abort.log"
echo "abort_run exit code: $code"
test "$code" -eq 2
grep -Fq "No active run to abort" "$COLCON_WS/abort.log"
sha256sum -c "$COLCON_WS/result.sha256"
echo "Report: $COLCON_WS/report/run-report.md"
'@

# Pass a file path to WSL so PowerShell does not reinterpret the Bash code.
$tempScript = [IO.Path]::GetTempFileName()
try {
    [IO.File]::WriteAllText($tempScript, ($script -replace '\r\n', "`n") + "`n", [Text.UTF8Encoding]::new($false))
    $linuxScript = wsl -d Ubuntu-22.04 --exec wslpath -a -u ($tempScript.Replace('\', '/'))
    if ($LASTEXITCODE -ne 0 -or -not $linuxScript) { throw 'Could not locate the script in WSL.' }
    wsl -d Ubuntu-22.04 --exec bash $linuxScript
    if ($LASTEXITCODE -ne 0) { throw 'Installed command verification failed.' }
} finally {
    Remove-Item -LiteralPath $tempScript -ErrorAction SilentlyContinue
}
```

The checkout-root verification completed successfully. The Markdown export matched the terminal report, the abort command returned 2 for an inactive run ID, and the saved result passed its SHA-256 check.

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
| A3 Fault activation fails | Record the error and reject the intended fault test. | FakeAutoware saved an error verdict and zero dropped messages when the run ended before the fault started. [Hosted FakeAutoware job](https://github.com/segurap/driveguard/actions/runs/45262673907/job/138001292737) | **Verified with FakeAutoware** |
| A4 Run times out | End the run and evaluate the available evidence. | The runner returns 1 and saves the `fail_timeout` verdict, reason, and maximum speed. The regression passed on `d901ed0`. [Hosted FakeAutoware job](https://github.com/segurap/driveguard/actions/runs/45252408163/job/137965234148) | **Verified with FakeAutoware** |
| A5 Required evidence unavailable | Mark affected metrics unavailable and reject the run as invalid. | A FakeAutoware regression removes the LiDAR timing input and verifies that the runner saves an error without a fault score or fabricated metrics. The regression passed locally. [Runner integration tests](../driveguard_scenario_runner/test/test_runner_fake_stack.py) | **Verified locally for missing LiDAR timing. Hosted rerun pending.** |
| A6 Operator aborts | Execute the UC-03 flow. | See UC-03 below. | **Partial** |
| A7 Result storage fails | Report the failure without confirming successful storage. | The test blocked the result path. The runner returned 2, reported the error, ran simulator cleanup, and left the saved scenario and no partial result file. [Hosted FakeAutoware job](https://github.com/segurap/driveguard/actions/runs/45262673907/job/138001292737) | **Verified with FakeAutoware** |


## UC-03 Abort an active test

The live Autoware B run `20261123-215617_shinjuku_spawn_to_lanelet136` used an L40S and matched the pinned Autoware commit `5b27e88e84683deb4afaf0aa917f80082a608871`. The verifier requested abort at 0.110 m/s. The result recorded `aborted` and `stopped`, with a configured stop threshold of 0.1 m/s and a 2 s hold. The verifier exited 0. [Result](../results/20261123-215617_shinjuku_spawn_to_lanelet136/result.json) ? [Verifier log](../results/20261123-215617_shinjuku_spawn_to_lanelet136/logs/live.log) ? [Build log](../results/20261123-215617_shinjuku_spawn_to_lanelet136/logs/build.log) ? [Source hashes](../results/20261123-215617_shinjuku_spawn_to_lanelet136/logs/source-sha256.txt)

Requirements FR-07 through FR-10 and FR-12.

| Flow | Expected behavior | Observed evidence | Status |
|---|---|---|---|
| Main | Record the abort, deactivate the fault, request a stop, and save the observed outcome. | FakeAutoware confirmed a stop after an abort and verified that an active GNSS fault ended before the stop request. Live AWSIM with Autoware B confirmed the stop after a moving abort. [Hosted FakeAutoware checks](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) ? [Live result](../results/20261123-215617_shinjuku_spawn_to_lanelet136/result.json) | **Verified for the agreed scope** |
| A1 Stop interface unavailable | Report that the stop request could not be sent. | FakeAutoware verified the unavailable-interface outcome. [Hosted FakeAutoware checks](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) | **Verified with FakeAutoware** |
| A2 Vehicle does not stop | Record the timeout if the vehicle fails to stop. | FakeAutoware verified the timeout outcome. [Hosted FakeAutoware checks](https://github.com/segurap/driveguard/actions/runs/45234299636/job/137901800510) | **Verified with FakeAutoware** |
| A3 No test active | Report that there is no active test to abort. | The installed ROS 2 command reported no active run and returned exit code 2. [Build and verification log](evidence/task-4.7/uc03-installed-abort-467cbde3-987b-4c4e-a277-6d46479c9b39.log) | **Verified locally** |


## UC-04 Compare Autoware configurations

Requirements FR-03, FR-11, FR-12, and FR-13.

| Flow | Expected behavior | Observed evidence | Status |
|---|---|---|---|
| Main | Check equivalence and present metrics, verdicts, and stack identity. | The `d6e936e` installed export marked the pair comparable. Both verdicts were `pass` and all selected metrics matched. [Installed scorecard](../results/driveguard_config_compare/baseline/comparison.md) | **Verified** |
| A1 Conditions differ | Flag the mismatch and block the metric comparison. | The passing comparator suite covers differences in scenario, simulator pins, and fault parameters. [Tests](../driveguard_scenario_runner/test/test_compare.py) · [Reported results](https://github.com/segurap/driveguard/pull/7#issuecomment-7077491796) | **Verified** |
| A2 Runs invalid or aborted | Display the verdict and omit metric comparison. | The regression now checks that both `error` and `aborted` remain visible in the reports and are excluded from metric comparison. Both passed locally. [Comparator tests](../driveguard_scenario_runner/test/test_compare.py) | **Verified locally for both verdicts. Hosted rerun pending.** |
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
| **NFR-003 Independent evaluation** | Trace primary metrics to AWSIM observations and label Autoware diagnostics separately. | AWSIM velocity samples supply speed and simulation time. Fault scoring uses the observed fault start and those speed samples. For route completion the monitor uses Autoware's arrival state, then checks the AWSIM GNSS position proxy against the goal tolerance. Autoware mode and MRM events are saved as diagnostics. [AWSIM inputs](../driveguard_scenario_runner/driveguard_scenario_runner/awsim.py) · [Monitor](../driveguard_scenario_runner/driveguard_scenario_runner/monitor.py) · [Fault scoring](../driveguard_scenario_runner/driveguard_scenario_runner/scoring.py) · [Adapter diagnostics](../driveguard_scenario_runner/driveguard_scenario_runner/autoware_adapter.py) | **Partial.** Route completion still relies on Autoware's arrival state, and the saved baseline has no independent collision metric. |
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
