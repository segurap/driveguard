# DriveGuard run report

- Run ID: 20261129T141849Z_shinjuku_spawn_to_lanelet136
- Scenario: shinjuku_spawn_to_lanelet136
- Mode: launch
- Outcome: passed
- Verdict: pass
- Explanation: No explanation recorded.
- Result evidence: `/workspace/pr27-evidence.WGRS1W/results/20261129T141849Z_shinjuku_spawn_to_lanelet136/result.json`

## Metrics

| Metric | Value | Unit |
| --- | --- | --- |
| drive_sim_time_s | 138.04 | s |
| distance_traveled_m | 415.64 | m |
| max_speed_mps | 4.25 | m/s |
| final_distance_to_goal_m | 0.85 | m |

## Recorded configuration

```json
{
  "stack": {
    "name": "autoware-b",
    "autoware_dir": "/home/dev/autoware-b",
    "autoware_commit": "5b27e88",
    "expected_commit": "5b27e88e84683deb4afaf0aa917f80082a608871",
    "commit_match": true
  },
  "versions": {
    "driveguard": "fa6722b",
    "autoware": "5b27e88",
    "pins": {
      "AUTOWARE_COMMIT": "5b27e88e84683deb4afaf0aa917f80082a608871",
      "CENTERPOINT_REVISION": "v3.0",
      "AWSIM_URL": "https://github.com/autowarefoundation/AWSIM/releases/download/v2.0.1/AWSIM-Demo-Lightweight.zip",
      "AWSIM_SHA256": "ed44242d0c38edb9d0113385bf3381a2ac2316ec031de3e9853a061cbfaee328",
      "MAP_URL": "https://github.com/autowarefoundation/AWSIM/releases/download/v2.0.0/Shinjuku-Map.zip",
      "MAP_SHA256": "f545e05d5ff3df2c7f51c57a8252003bee5777c055482e04dface02b93b579be"
    },
    "autoware_patches": [
      "core/autoware_core/0001-ekf-empty-queue-diagnostics.patch",
      "launcher/autoware_launch/0001-adapi-diag-timeouts.patch",
      "launcher/autoware_launch/0002-driveguard-lidar-input.patch"
    ]
  },
  "fault": null
}
```

## Scenario settings

Evidence: `/workspace/pr27-evidence.WGRS1W/results/20261129T141849Z_shinjuku_spawn_to_lanelet136/scenario.yaml`

```yaml
# Baseline drive, no faults: from AWSIM's spawn point ~415 m along the main road through two traffic lights
# (~165 m and ~357 m), ending on lanelet 136 (straight, 3.0 m wide) before the left turn at ~440 m.
name: shinjuku_spawn_to_lanelet136
description: Shinjuku baseline drive from the AWSIM spawn point through two traffic lights to lanelet 136, no faults.

# AWSIM always spawns the ego here. Giving it explicitly makes localization start from the same
# guess every run; remove it to let Autoware initialize from GNSS instead.
initial_pose:
  x: 81377.393
  y: 49916.910
  z: 41.242
  yaw: 0.5894

goal:
  x: 81714.900
  y: 50093.004
  z: 41.201
  yaw: 1.7522

stack_ready_timeout_s: 900   # maximum per readiness stage; return early when ready
drive_timeout_s: 600
stuck_timeout_s: 120         # long enough for a red light
```
