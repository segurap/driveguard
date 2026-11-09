# driveguard_scenario_runner

Runs one scenario end to end, optionally with a fault. Starts AWSIM + Autoware, localizes, sets a route to the goal,
engages, watches the drive and writes a verdict.

Only talks to autoware through the AD API (`/api/...`) behind `StackAdapter` in adapter.py, so using a different
stack = writing a new adapter.

## build

inside the driveguard-dev container:

    cd ~/driveguard_ws && colcon build --packages-select driveguard_scenario_runner
    source install/setup.bash

## run

    ros2 run driveguard_scenario_runner run_scenario \
      ~/driveguard_ws/src/driveguard/driveguard_scenario_runner/scenarios/shinjuku_spawn_to_lanelet136.yaml --rviz

this launches awsim and autoware itself and shuts them down after (needs gpu + display, run host-up.sh first).
If you already have them up from autoware_LTerm1/LTerm2 use `--attach` instead. --attach only works once per
awsim session since the car doesnt go back to spawn after a drive.

The baseline sets `require_traffic_lights: true`. After the route is accepted, the
runner waits for a new message on Autoware's traffic-signal output before engaging.
Its `stack_ready_timeout_s: 900` is a maximum for each readiness stage, not a fixed
delay or a total startup deadline. The traffic-light wait has its own deadline after
routing and returns as soon as output arrives; a timeout produces `error` before the
drive starts. Other scenarios default to `require_traffic_lights: false`.

On a new GPU, the fine detector and car/pedestrian classifiers may need to build
TensorRT engines. This check verifies live output delivery, not detection accuracy
or the presence of a particular signal. You can still use the existing environment
launchers for warm-up, then run with `--attach`.

exit codes: 0 = pass, 1 = stack failed the scenario, 2 = setup error / couldnt run / aborted with Ctrl+C

results go in `results/<timestamp>_<scenario>/`: result.json (verdict, reason, metrics, diagnostics, versions +
pins.env), a copy of the scenario, and logs/awsim.log + logs/autoware.log in launch mode.

verdicts: pass, fail_timeout, fail_stuck, fail_off_goal (says arrived but more than arrival_tolerance_m from the
goal), fail_route_lost, fail_no_stop (fault runs only, see faults), aborted (Ctrl+C), error

## new scenarios

copy scenarios/shinjuku_spawn_to_lanelet136.yaml and change `goal:`. x/y/heading from rviz "2D Goal Pose", z from a
nearby point (shinjuku roads are about 41 m). yaw has to match the lane direction or autoware rejects the route

## faults

a scenario can have one fault, right now only `lidar_dropout` (example in scenarios/shinjuku_lidar_dropout.yaml):

    faults:
      - type: lidar_dropout
        start_after_s: 30   # sim seconds after engage
        duration_s: 10
        max_time_to_stop_s: 10

the runner sits between awsim and autoware and passes the lidar through, except during the fault where it drops
it. this needs driveguard-env's `0002-driveguard-lidar-input.patch` on autoware, and doesnt work with `--attach`.

a fault run is scored on how the car reacted to the fault, not on reaching the goal. it passes if the car stops
within `max_time_to_stop_s` of the first dropped scan, else fail_no_stop. stopped = slower than `stuck_speed_mps`
for `stopped_hold_s` in a row (default 2 s, can be set in the scenario). the drive still goes on after the fault, and
how it ended (reached the goal, stuck, ...) is saved as `drive_result` but doesnt change the verdict.

the run is an error if autoware can still get lidar without going through the runner, or if the drive ends before
the fault starts.

result.json has:
- `fault`: the planned window and when scans were really dropped (`dropped_sim_s`)
- `fault_score`: time to stop and distance driven after the fault, plus the limits it was scored against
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
