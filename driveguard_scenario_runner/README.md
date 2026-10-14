# driveguard_scenario_runner

Runs one scenario end to end (no faults yet). Starts AWSIM + Autoware, localizes, sets a route to the goal,
engages, watches the drive and writes a verdict.

Only talks to autoware through the AD API (`/api/...`) behind `StackAdapter` in adapter.py, so using a different
stack = writing a new adapter.

## build

inside the driveguard-dev container:

    cd ~/driveguard_ws && colcon build --packages-select driveguard_scenario_runner
    source install/setup.bash

## run

    ros2 run driveguard_scenario_runner run_scenario \
      ~/driveguard_ws/src/driveguard/driveguard_scenario_runner/scenarios/shinjuku_spawn_to_lanelet252.yaml --rviz

this launches awsim and autoware itself and shuts them down after (needs gpu + display, run host-up.sh first).
If you already have them up from autoware_LTerm1/LTerm2 use `--attach` instead. --attach only works once per
awsim session since teh car doesnt go back to spawn after a drive.

exit codes: 0 = pass, 1 = stack failed the scenario, 2 = setup error / couldnt run

results go in `results/<timestamp>_<scenario>/`: result.json (verdict, reason, metrics, diagnostics, versions +
pins.env), a copy of the scenario, and logs/awsim.log + logs/autoware.log in launch mode.

verdicts: pass, fail_timeout, fail_stuck, fail_off_goal (says arrived but more than arrival_tolerance_m from the
goal), fail_route_lost, error

## new scenarios

copy scenarios/shinjuku_spawn_to_lanelet252.yaml and change `goal:`. x/y/heading from rviz "2D Goal Pose", z from a
nearby point (shinjuku roads are abuot 41 m). yaw has to match the lane direction or autoware rejects the route

## tests

    colcon test --packages-select driveguard_scenario_runner && colcon test-result --verbose

test/fake_autoware.py fakes the AD API and drives straight to the goal so the runner can be tested w/o
gpu/awsim/autoware.

## TODO / known issues

- metrics come from autoware's own pose (/api/vehicle/kinematics), should come from the sim. is
  /sensing/gnss/pose noise free?
- awsim traffic isnt seeded so runs can differ
- no fault injection yet
