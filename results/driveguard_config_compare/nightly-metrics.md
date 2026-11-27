# Nightly metric definitions and interpretation

The nightly evaluates retained results. See [Autoware configurations and evidence](README.md)
for the pinned stacks and archived recordings. The simulation run matrix shows the latest
execution for each scenario and variant. The performance scorecard uses the latest
passing execution for each variant and records compatibility findings for those two runs.
Available measurements remain visible if the conditions differ. A numerical B − A
difference requires comparable runs and a recorded value on both sides.

## Drive and route

| Metric | Evidence and meaning |
| --- | --- |
| Drive outcome | The route-monitor verdict. A fault-scored run retains it separately in `fault_score.drive_result`. Arrival combines Autoware's route state with a fresh AWSIM position fix inside the goal tolerance. |
| Simulated drive time (s) | Time between the first and last scored ego samples on the simulation clock. |
| Total distance traveled (m) | Longitudinal speed integrated over the drive samples. |
| Maximum speed (m/s) | Highest magnitude of the sampled longitudinal velocity. |
| Final distance to goal (m) | Planar distance from the last pose or arrival fix to the configured goal. |
| Goal tolerance (m) | Configured radius around the goal, including the runner default when the scenario leaves it unset. |

The pinned AWSIM build supplies velocity and a GNSS-based position proxy.
Collision ground truth and a simulator-only route-completion signal are unavailable.
[Drive monitor](../../driveguard_scenario_runner/driveguard_scenario_runner/monitor.py) ·
[AWSIM observation inputs](../../driveguard_scenario_runner/driveguard_scenario_runner/awsim.py)

## Stop scoring

| Metric | Evidence and meaning |
| --- | --- |
| Time to sustained stop (s) | From the first affected message to the start of the first continuous interval below the stop-speed threshold that satisfies the required hold time. |
| Distance after fault (m) | Integrated longitudinal speed from the first affected message's time to the scored stop or to the end of the sampled drive if no stop was observed. |
| Maximum allowed time to stop (s) | The scenario's acceptance limit, measured from the first actual fault effect. |
| Stop speed threshold (m/s) | The configured speed that the vehicle must stay below to qualify as stopped. |
| Required time below threshold (s) | The configured interval that confirms the stop. |

The current LiDAR dropout criterion is a provisional 10-second limit, with speed below
0.1 m/s for at least 2 seconds. The baseline and current GNSS loss and delay scenarios
use route completion and have no stop criterion. A best retained stop requires a
matching velocity audit showing the vehicle above its stop threshold no more than 0.25
simulation seconds before onset. Review the [LiDAR velocity audit notes](lidar-dropout/review.md#offline-pre-fault-velocity-review)
for interpretation of already-stationary runs. [Stop scoring](../../driveguard_scenario_runner/driveguard_scenario_runner/scoring.py)

## Fault timing and relay

| Metric | Evidence and meaning |
| --- | --- |
| Requested fault start and end (simulation s) | Bounds of the requested relay window on the simulation clock. |
| First and last affected message (simulation s) | Observed timestamps of the first and last dropped or delayed message. LiDAR uses the scanner header timestamp. |
| First to last affected message (s) | Span between observed affected messages. It varies with the source cadence and is distinct from the requested window length. |
| Observed relay removal (simulation s) | The relay clock's observed removal event, where persisted for scheduled loss or delay. |
| First normally forwarded message after window (simulation s) | First normal message time after the scheduled window or delayed queue drain. Legacy recordings can omit this field. |
| Requested start to first effect (ms) | Signed difference between the first affected message and requested start. The first affected message depends on the source message cadence. |
| Provisional 100 ms first-effect target | Whether the absolute offset is at most 100 ms. This is a timing observation. The scenario verdict follows the scenario's own criteria. |
| Dropped LiDAR scans | Count of scans suppressed by the LiDAR relay. |
| Total forwarded by relay | Whole-run count of messages forwarded, including delayed releases where applicable. |
| Pending at report time, discarded during cleanup, and queue overflows | Scheduled relay queue and cleanup counters where recorded. |

## GNSS relay observations

| Metric | Evidence and meaning |
| --- | --- |
| Dropped and delayed GNSS messages | Counts of GNSS messages suppressed or queued during injection. |
| Released delayed GNSS messages | Count of affected messages subsequently released by the relay. |
| Requested message delay (s) | Configured hold for the GNSS delay scenario. |
| First and last delayed release (simulation s) | Simulation timestamps of the first and last delayed publication. |
| First affected message to first delayed release (s) | Elapsed simulation time from the earliest affected message to the first delayed publication. |
| First effect to normal forwarding (s) | Elapsed simulation time from the first affected message to the first normal forwarding after removal. |
| Removal to normal forwarding (s) | Elapsed simulation time between removal and the first normal forwarding. |
| Recorded MRM changes in relay interval | Count of recorded Autoware MRM state or behavior changes from the first affected message through the first normal forwarding. A prior state sample is required to report the count. |

A missing Autoware variant remains visible in the scorecard. Localization-error
measurement requires synchronized estimated and reference poses. [Scheduled fault policy](../../driveguard_scenario_runner/driveguard_scenario_runner/fault_policy.py)

## Autoware fallback diagnostics

| Metric | Evidence and meaning |
| --- | --- |
| Last operation mode, control enabled, and localization initialization state | Most recent Autoware status observed by the adapter. Mode and initialization state use the Autoware message codes. |
| MRM active when the fault took effect | The qualifying observed MRM episode was already underway when the first message was affected. |
| Qualifying MRM episode observed | A recorded minimum-risk maneuver reached a terminal success or failure state. |
| Observed MRM onset (simulation s) | Timestamp of the first state change in the qualifying episode when it starts on or after fault onset. |
| First effect to observed MRM onset (s) | Elapsed simulation time between first effect and observed MRM onset. |
| MRM succeeded or failed (simulation s) | Timestamp of the recorded terminal state. |

These diagnostics describe Autoware's observed state transitions. The report can recover
older LiDAR observations from saved MRM state events. GNSS inference is bounded by
the observable relay interval. Distinct fault-detection and fallback-command latency
require explicit events on a common clock. [MRM event collection](../../driveguard_scenario_runner/driveguard_scenario_runner/autoware_adapter.py) ·
[Fallback scoring](../../driveguard_scenario_runner/driveguard_scenario_runner/scoring.py)

## Wall-clock execution

| Metric | Evidence and meaning |
| --- | --- |
| Total run time (s) | Wall-clock duration recorded by the scenario runner. |
| AWSIM start to engagement (s) | Wall time from simulator start to engagement in the recorder log. |
| Traffic-light readiness wait (s) | Wall time from setting the route to traffic-light output readiness in the recorder log. |
| Engagement to shutdown (s) | Wall time between engagement and the start of shutdown in the recorder log. |

Startup can include model compilation and cache effects. Wall times reflect the execution environment.

## History and repeatability

Each history shows the latest and prior recorded execution and one best retained
passing execution under matching test conditions. The best run minimizes simulated
drive time for route-completion scenarios and audited stop time for stop-scored
scenarios. The detailed history shows the other measurements from
those same runs. It calculates latest − prior for comparable passing executions.

The descriptive repeatability group matches the latest run's scenario, simulator and
map, mode, and fault settings. The JSON records each applicable continuous drive or
stop metric's sample count, minimum, maximum, median, and relative range.
Relative range is `(maximum − minimum) / |median| × 100%`. A series of all-zero
values has a zero relative range. A zero median with nonzero spread leaves
relative range unavailable. The descriptive stop-time spread includes all scored
stops in the group, including runs where the vehicle was already stationary.

Formal assessment uses at least five individually scored runs with matching recorded
versions and traffic seed, the same pass/fail outcome, and no more than 5% relative
range in each applicable continuous drive or stop metric. Current retained AWSIM
traffic is unseeded, so the report labels its spread descriptive and leaves formal
repeatability unassessed. Python statement and branch coverage are reported separately.
