# driveguard_scenario_runner

Runs one scenario end to end, optionally with a fault. Starts AWSIM + Autoware, localizes, sets a route to the goal,
engages, watches the drive and writes a verdict.

Only talks to autoware through the AD API (`/api/...`) behind `StackAdapter` in adapter.py, so using a different
stack = writing a new adapter.

## build

Copy the repository to `~/driveguard_ws/src/driveguard` in the existing
`driveguard-env` container. After the copy, open a shell **inside the container**
as `dev` and run the build from **`~/driveguard_ws`**, the colcon workspace root:

```bash
cd "$HOME/driveguard_ws"
source /opt/ros/humble/setup.bash
source "$HOME/autoware/install/setup.bash"
colcon build --packages-select driveguard_scenario_runner
source install/setup.bash
```

This creates `~/driveguard_ws/install/setup.bash`. The `install` directory belongs
to the workspace, not inside `src/driveguard/`.

## run

For camera recording, optional AWSIM-window video/ROS bags, drive-only video exports,
and checksummed backup, see
[Recorded Pod runs](../docs/driveguard_config_compare/recording-guide.md). This uses the runner below
in launch mode, with manual Pod-terminal and Windows-wrapper instructions.
The runner owns AWSIM and Autoware startup and shutdown.

    bash ~/driveguard_ws/src/driveguard/driveguard_scenario_runner/run.sh --rviz

`run.sh` sets the TensorRT thread limits, sources ROS/Autoware/the built workspace,
and calls the existing runner with the preconfigured scenario. If the workspace setup
file is missing, it builds the package first. Rebuild explicitly after changing the
package. It locates the YAML relative to itself. Other runner options, such as
`--attach` and `--results-dir`, pass through unchanged. For another scenario,
set `SCENARIO=/absolute/path/to/scenario.yaml` when invoking the script.

**Normal use:** Run the command above without `--attach`. The runner starts AWSIM and
Autoware, submits the preconfigured route, waits for the required readiness checks,
drives, and shuts both processes down. You do not need to start `autoware_LTerm1` or
`autoware_LTerm2` first: the Autoware adapter calls the container's installed
`autoware_LTerm2` internally, preserving its preflight, thread limits, and LiDAR-driver
configuration workaround. Stop any existing AWSIM/Autoware instances before using this mode.

**Optional attach mode:** If you deliberately started AWSIM and Autoware separately,
add `--attach`. The runner submits the scenario and leaves those processes running.
For this baseline, the vehicle must be at the configured spawn pose. After a drive,
restart AWSIM before repeating the baseline; attach mode does not reset the vehicle.

**Required in both modes:** A working NVIDIA GPU and GPU-backed display. On a local
GPU host, run the environment's `host/host-up.sh` on the host before entering the
container. On a Cloud GPU with the container's display already running, no separate
`host-up.sh` step is needed.

By default, after the route is accepted, the runner waits for a fresh message on
Autoware's traffic-signal output before engaging. Set `require_traffic_lights: false`
in a scenario only when traffic-light perception is not required. The
`stack_ready_timeout_s` is a maximum for each readiness stage, not a fixed delay
or total startup deadline. It defaults to 300 seconds; the shipped Shinjuku
scenarios set it to 900 seconds. The traffic-light wait has its own deadline and
returns as soon as output arrives; a timeout produces `error` before the drive starts.

On a new GPU, the fine detector and car/pedestrian classifiers may need to build
TensorRT engines. This check verifies live output delivery, not detection accuracy
or the presence of a particular signal. You can use the environment launchers for
warm-up, then invoke `run.sh --attach`. In normal launch mode the adapter uses
`autoware_LTerm2` to apply the environment setup automatically.

exit codes: 0 = passed, 1 = failed (stack failed the scenario), 2 = invalid (setup error / couldnt run / no sim
data) or aborted with Ctrl+C / SIGTERM

results go in `results/<UTC timestamp>_<scenario>/`: result.json (verdict, reason, metrics, diagnostics, versions +
pins.env), a copy of the scenario, and logs/awsim.log + logs/autoware.log in launch mode.

verdicts: pass, fail_timeout, fail_stuck, fail_off_goal (says arrived but more than arrival_tolerance_m from the
goal), fail_route_lost, fail_no_stop (fault runs only, see faults), no_sim_data (drive ended, by arrival, lost
route or timeout, before awsim sent speed and position), aborted (Ctrl+C), error

result.json `outcome` is passed / failed / aborted / invalid: pass -> passed, fail_* -> failed,
aborted -> aborted, no_sim_data and error -> invalid. `verdict` and `reason` say why.

## stack configurations

The runner supports two Autoware configurations (FR-03). A profile YAML in
`driveguard_scenario_runner/configs/` names the workspace, launcher, and expected Autoware commit:

- `autoware-a` (default): team reference snapshot at `~/autoware`, top-level commit
  `c2005594240cc60d7e143f4ddbbb5d266a8ee019` (driveguard-env `pins.env` and
  `autoware.lock.repos`). Its declared components are Core **1.9.0**, Universe
  **0.52.1**, and Launch **0.52.0**. The top-level snapshot has no exact matching
  release tag; Core's version alone does not name the overall Autoware release.
- `autoware-b`: Autoware release 1.8.0 at `~/autoware-b`, selected by the standalone
  B image or an optional second workspace (`pins-b.env` + `autoware-b.lock.repos`).
  The completed comparison used separate A/B images and Pods; see the
  [GPU runbook](../docs/driveguard_config_compare/gpu-runbook.md).

Select one per run:

    bash run.sh --stack-config autoware-b

From an arbitrary working directory, an absolute profile YAML path avoids a
bare profile name colliding with an existing directory. The recording supervisor
already passes absolute profile paths. Do not insert an extra `--` before options.

In launch mode the runner verifies the workspace's Git commit against the profile's
`expected_autoware_commit` and refuses to run on a mismatch, so results are never attributed to the
wrong configuration. The selection is recorded in `result.json` under `stack` (name, directory,
actual commit, match flag). In attach mode the commit cannot be verified; the profile is recorded
as-is. A custom profile can be passed as a YAML path instead of a name.

## comparing configurations

`compare_runs` compares one run from each configuration (FR-13, FR-14).
For downloaded recording bundles, the repository's [comparison preparation guide](../driveguard_config_compare/README.md)
provides a local script that verifies archives, selects evidence, and generates
these same reports without ROS. For existing run directories:

    ros2 run driveguard_scenario_runner compare_runs results/<run_a> results/<run_b> --output-dir results/<comparison>

It first checks the runs are comparable: same scenario definition, same fault settings, same mode,
and identical AWSIM/map pins. Any mismatch is reported with the differing field and both values, and
blocks the metric comparison (exit code 2). Runs whose verdict is `error`, `aborted` or `no_sim_data` stay in the
report but are excluded from metrics. The two runs must come from *different* stack configurations,
otherwise it is flagged as not a configuration comparison. Output: `comparison.json`
(machine-readable findings, metrics, deltas) and `comparison.md` (side-by-side scorecard with
units). Every report carries the caveat that AWSIM traffic is unseeded, so single-run metric deltas
include traffic noise; repeat runs before drawing conclusions from small differences.

## new scenarios

copy scenarios/shinjuku_spawn_to_lanelet136.yaml and change `goal:`. x/y/heading from rviz "2D Goal Pose", z from a
nearby point (shinjuku roads are about 41 m). yaw has to match the lane direction or autoware rejects the route

## faults

A scenario can have one fault: `lidar_dropout`, `gnss_loss`, or `message_delay`. The existing LiDAR example is:

    faults:
      - type: lidar_dropout
        start_after_s: 30   # sim seconds after engage
        duration_s: 10
        max_time_to_stop_s: 10

GNSS loss drops `/sensing/gnss/pose_with_covariance` messages, and message delay can target `gnss` or `lidar`. For example:

    faults:
      - type: message_delay
        target: gnss
        start_after_s: 30
        duration_s: 10
        delay_s: 1
        max_pending: 100

See `scenarios/shinjuku_gnss_loss.yaml` and `scenarios/shinjuku_gnss_delay.yaml`. The new relay uses `/clock`; it preserves message bytes and header stamps and releases queued messages on simulation time. It records the planned window, first and last affected message, removal, delayed releases, counts, and cleanup in `result.json`. Queue overflow, a clock regression, missing clock, missing subscriber, incompatible endpoints, or a bypass produces an error. Pending messages are discarded on cleanup. A run ending before scheduled removal or queue drainage is an error. A new fault without `max_time_to_stop_s` keeps the normal drive verdict; add that optional criterion only when a stop is a justified requirement. With it, `fault_score` also gets the `fallback_*` timing described under lidar dropout, measured from the first affected message.

### How message delay works

The relay subscribes to one supported raw sensor topic and publishes the same serialized messages to a separate stack-facing topic. It forwards messages normally until the configured start, then queues each message arriving during the half-open fault window. It releases the message on a `/clock` update once at least `delay_s` simulation seconds have elapsed since the relay received it. For example, if the window is `[130, 140)` and `delay_s` is 1, a message received at simulation time 132 is eligible for release at 133. The actual release may be later if clock updates or callback processing are delayed. Header timestamps and payloads are preserved, so a consumer sees the message's original acquisition timestamp.

At the end of the window, new messages are no longer given the configured delay, but they cannot overtake earlier queued messages. The queue drains as `/clock` advances; when it is empty, new messages pass through normally. If simulation time pauses, scheduled releases pause too. If the queue would exceed `max_pending`, the relay records an error. On early cleanup, remaining queued messages are discarded and counted. Actual effect, removal, and release observations are recorded in the fault report; they are distinct from the requested schedule.

Message delay is currently limited to these explicitly implemented targets; it cannot be applied to an arbitrary broadcaster or ROS topic through configuration alone:

| Target | Input topic | ROS message type | Stack-facing output |
| --- | --- | --- | --- |
| `gnss` | `/sensing/gnss/pose_with_covariance` | `geometry_msgs/msg/PoseWithCovarianceStamped` | `/sensing/gnss/pose_with_covariance_driveguard` |
| `lidar` | `/sensing/lidar/top/pointcloud_raw_ex` | `sensor_msgs/msg/PointCloud2` | `/sensing/lidar/top/pointcloud_raw_ex_driveguard` |

The GNSS relay subscribes with sensor-data QoS and publishes its injected output reliably, as required by the pinned Autoware pose initializer. These are separate DDS connections: reliable output cannot recover input samples lost before reaching the relay. LiDAR retains sensor-data QoS on both sides. The runner checks the discovered endpoint profiles and rejects incompatible wiring.

Adding another target requires its topic names and ROS type, appropriate QoS and queue sizing, a relay mapping, stack-side remapping, wiring checks, and tests. The underlying delay policy works with opaque messages, but the ROS adapter and the consuming stack must explicitly support the target. A delay tests only the selected path; publishers or subscribers that bypass it are not delayed, and the graph check rejects known bypasses.

### Configure Autoware for sensor faults

Inside the GPU container, run `bash ci/setup_env.sh` from the DriveGuard
checkout. Setup checks the GNSS and LiDAR remaps in the built `~/autoware`
workspace and repairs whichever is missing. Set `DRIVEGUARD_AUTOWARE_WS` to
select another workspace. The two repairs rebuild `tier4_localization_launch`
and `common_sensor_launch`, respectively.

For a read-only check or to run only the Autoware setup step, use:

```bash
python3 -m integration.setup_autoware_faults --check
python3 -m integration.setup_autoware_faults
```

The canonical patch files live under
`driveguard-env/patches/launcher/autoware_launch/` as
`0002-driveguard-lidar-input.patch` and `0003-driveguard-gnss-input.patch`.
DriveGuard's setup can repair existing Pods using their local launch sources.
Fake-stack tests already subscribe to the injected topics.

In runner launch mode, GNSS fault scenarios set `DRIVEGUARD_GNSS_INPUT` to `/sensing/gnss/pose_with_covariance_driveguard` for the Autoware process. In attach mode, set the equivalent mapping before starting Autoware. The runner's graph checks reject missing or bypassing consumers, but they cannot prove that a consumer uses GNSS continuously. The pinned default maps this stream to pose initialization, so a post-engage GNSS outage may not affect driving. Other GNSS consumers must also be remapped. Validate the real ROS graph and scenario behavior in the target environment. LiDAR delay uses the existing LiDAR input patch instead.

the runner sits between awsim and autoware and passes the lidar through, except during the fault where it drops
it. this needs driveguard-env's `0002-driveguard-lidar-input.patch` on autoware, and doesnt work with `--attach`.

With `max_time_to_stop_s`, a fault run is scored on how the car reacted to the fault, not on reaching the goal. it passes if the car stops
within `max_time_to_stop_s` of the first affected message, else fail_no_stop. stopped = slower than `stuck_speed_mps`
for `stopped_hold_s` in a row (default 2 s, can be set in the scenario). the drive still goes on after the fault, and
how it ended (reached the goal, stuck, ...) is saved as `drive_result` but doesnt change the verdict.

the run is an error if autoware can still get lidar without going through the runner, or if the drive ends before
the fault starts.

result.json has:
- `fault`: the planned window, when scans were really dropped (`dropped_sim_s`, `injection_error_s` is how late the
  first one was) and when lidar came back (`restored_sim_s`)
- `fault_score`: time to stop and distance driven after the fault, plus the limits it was scored against. also when
  autoware's mrm kicked in and how it ended (`fallback_*`), not part of the verdict. mrm flickers that end on their
  own are skipped
- `diagnostics.mrm_events`: what autoware itself did about it (emergency stops etc), not part of the score

## tests

    colcon test --packages-select driveguard_scenario_runner && colcon test-result --verbose

test/fake_autoware.py fakes the AD API and drives straight to the goal so the runner can be tested w/o
gpu/awsim/autoware.

## TODO / known issues

- metrics come from what awsim publishes, not autoware: speed from /vehicle/status/velocity_status (30 Hz) and
  position from /sensing/gnss/pose (1 Hz, ~0.7 m ahead of base_link). distances integrate speed. awsim v2.0.1 has
  no /awsim/ground_truth topic and nothing for collisions, so collisions aren't scored
- awsim traffic isnt seeded so runs can differ
- max_time_to_stop_s in the example is a placeholder
- a fault run where the car stops and stays stopped still waits stuck_timeout_s before the run ends
- if the car is already stopped (red light) when the fault starts it counts as stopping right away. start faults
  where the car is driving
