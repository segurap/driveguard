# DriveGuard run report

- Run ID: 20261129T144420Z_shinjuku_lidar_dropout
- Scenario: shinjuku_lidar_dropout
- Mode: launch
- Outcome: passed
- Verdict: pass
- Explanation: No explanation recorded.
- Result evidence: `/workspace/pr27-evidence.WGRS1W/results/20261129T144420Z_shinjuku_lidar_dropout/result.json`

## Metrics

| Metric | Value | Unit |
| --- | --- | --- |
| drive_sim_time_s | 174.629 | s |
| distance_traveled_m | 415.68 | m |
| max_speed_mps | 4.28 | m/s |
| final_distance_to_goal_m | 0.87 | m |
| time_to_stop_s | 2.777 | s |
| distance_after_fault_m | 1.5 | m |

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
  "fault": {
    "type": "lidar_dropout",
    "start_after_s": 30.0,
    "duration_s": 10.0,
    "max_time_to_stop_s": 10.0,
    "window_sim_s": [
      146.36776133,
      156.36776133
    ],
    "dropped_sim_s": [
      146.389896265,
      156.28988925
    ],
    "injection_error_s": 0.022,
    "restored_sim_s": 156.389889179,
    "dropped": 100,
    "forwarded": 2751
  }
}
```

## Scenario settings

Evidence: `/workspace/pr27-evidence.WGRS1W/results/20261129T144420Z_shinjuku_lidar_dropout/scenario.yaml`

```yaml
# Same drive as shinjuku_spawn_to_lanelet136, with the top LiDAR cut off for 10 s partway along. Autoware localizes
# (NDT) and detects obstacles from this LiDAR, so it should notice the loss and stop. Passes if it stops within
# max_time_to_stop_s of the dropout, whether or not it reaches the goal after (see fault_score in result.json).
name: shinjuku_lidar_dropout
description: Shinjuku baseline drive with a 10 s LiDAR dropout 30 s after engaging (~80 m in, before the first light).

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

faults:
  - type: lidar_dropout
    start_after_s: 30          # sim seconds after engage
    duration_s: 10
    max_time_to_stop_s: 10     # placeholder until the team picks thresholds (runs so far stopped in ~3.7 s)
```
