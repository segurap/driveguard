# driveguard_scenario_runner

Runs one scenario end to end, optionally with a fault. Starts AWSIM + Autoware, localizes, sets a route to the goal,
engages, watches the drive and writes a verdict.

Only talks to autoware through the AD API (`/api/...`) behind `StackAdapter` in adapter.py, so using a different
stack = writing a new adapter.

## build

Inside the existing driveguard-env container as `dev`, place the `driveguard` repository
under `~/driveguard_ws/src/`. The package is then at
`~/driveguard_ws/src/driveguard/driveguard_scenario_runner/`. Build from the workspace root:

    cd ~/driveguard_ws && colcon build --packages-select driveguard_scenario_runner

This creates `~/driveguard_ws/install/setup.bash`. The `install` directory belongs
to the workspace, not inside `src/driveguard/`.

## run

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

The baseline sets `require_traffic_lights: true`. After the route is accepted, the
runner waits for a new message on Autoware's traffic-signal output before engaging.
Its `stack_ready_timeout_s: 900` is a maximum for each readiness stage, not a fixed
delay or a total startup deadline. The traffic-light wait has its own deadline after
routing and returns as soon as output arrives; a timeout produces `error` before the
drive starts. Other scenarios default to `require_traffic_lights: false`.

On a new GPU, the fine detector and car/pedestrian classifiers may need to build
TensorRT engines. This check verifies live output delivery, not detection accuracy
or the presence of a particular signal. You can still use the existing environment
launchers for warm-up, then invoke `run.sh --attach`. In normal launch mode the adapter
uses `autoware_LTerm2` to apply that same environment setup automatically.

exit codes: 0 = pass, 1 = stack failed the scenario, 2 = setup error / couldnt run

results go in `results/<timestamp>_<scenario>/`: result.json (verdict, reason, metrics, diagnostics, versions +
pins.env), a copy of the scenario, and logs/awsim.log + logs/autoware.log in launch mode.

verdicts: pass, fail_timeout, fail_stuck, fail_off_goal (says arrived but more than arrival_tolerance_m from the
goal), fail_route_lost, error

## new scenarios

copy scenarios/shinjuku_spawn_to_lanelet136.yaml and change `goal:`. x/y/heading from rviz "2D Goal Pose", z from a
nearby point (shinjuku roads are about 41 m). yaw has to match the lane direction or autoware rejects the route

## faults

a scenario can have one fault, right now only `lidar_dropout` (example in scenarios/shinjuku_lidar_dropout.yaml):

    faults:
      - type: lidar_dropout
        start_after_s: 30   # sim seconds after engage
        duration_s: 10

the runner sits between awsim and autoware and passes the lidar through, except during the fault where it drops
it. this needs driveguard-env's `0002-driveguard-lidar-input.patch` on autoware, and doesnt work with `--attach`.

the run is an error if autoware can still get lidar without going through the runner, or if the drive ends before
the fault starts.

result.json shows when the fault happened under `fault`, and what autoware did about it (emergency stops etc)
under `diagnostics.mrm_events`.

## tests

    colcon test --packages-select driveguard_scenario_runner && colcon test-result --verbose

test/fake_autoware.py fakes the AD API and drives straight to the goal so the runner can be tested w/o
gpu/awsim/autoware.

## TODO / known issues

- metrics come from autoware's own pose (/api/vehicle/kinematics), should come from the sim. is
  /sensing/gnss/pose noise free?
- awsim traffic isnt seeded so runs can differ
- no pass/fail criteria for how the stack reacts to a fault yet, still has to reach the goal
