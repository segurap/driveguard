# DriveGuard run report

- Run ID: 20261129T143850Z_shinjuku_gnss_loss
- Scenario: shinjuku_gnss_loss
- Mode: launch
- Outcome: passed
- Verdict: pass
- Explanation: No explanation recorded.
- Result evidence: `/workspace/pr27-evidence.WGRS1W/results/20261129T143850Z_shinjuku_gnss_loss/result.json`

## Metrics

| Metric | Value | Unit |
| --- | --- | --- |
| drive_sim_time_s | 176.5 | s |
| distance_traveled_m | 415.65 | m |
| max_speed_mps | 4.39 | m/s |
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
  "fault": {
    "type": "gnss_loss",
    "window_sim_s": [
      144.46991888399998,
      154.46991888399998
    ],
    "window_entry": {
      "sim_s": 144.489897611,
      "wall_s": 1082169.850763598
    },
    "first_effect": {
      "sim_s": 144.989897257,
      "wall_s": 1082170.318409189
    },
    "last_effect": {
      "sim_s": 153.98989088,
      "wall_s": 1082179.36443249
    },
    "removal": {
      "sim_s": 154.474866262,
      "wall_s": 1082179.788693069
    },
    "removal_reason": "scheduled",
    "first_release": null,
    "last_release": null,
    "released_delayed": 0,
    "first_normal_after_removal": {
      "sim_s": 154.989890171,
      "wall_s": 1082180.371099195
    },
    "dropped": 10,
    "delayed": 0,
    "forwarded": 276,
    "pending": 0,
    "discarded": 0,
    "overflow": 0,
    "closed": true,
    "target": "gnss",
    "input_topic": "/sensing/gnss/pose_with_covariance",
    "output_topic": "/sensing/gnss/pose_with_covariance_driveguard",
    "start_after_s": 30.0,
    "duration_s": 10.0,
    "delay_s": null,
    "max_time_to_stop_s": null,
    "error": null
  }
}
```

## Scenario settings

Evidence: `/workspace/pr27-evidence.WGRS1W/results/20261129T143850Z_shinjuku_gnss_loss/scenario.yaml`

```yaml
# The baseline route with a temporary loss of stack-facing GNSS pose messages.
# Requires the GNSS relay/remapping described in the package README. The pinned
# Autoware configuration uses this stream for pose initialization, so losing it
# after initialization may not affect driving.
name: shinjuku_gnss_loss
description: Drop stack-facing GNSS pose messages for 10 simulation seconds.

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
  - type: gnss_loss
    start_after_s: 30    # start 30 simulation seconds after autonomous engagement
    duration_s: 10       # drop messages arriving in the following 10 simulation seconds
    # Optional: max_time_to_stop_s requires a stop within that many simulation
    # seconds of the first dropped message. Without it, use the drive verdict.
```
