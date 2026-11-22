# Runtime patch context supplied by the operator session

Before `recorded-a-lidar-001` and `recorded-a-full-003`, the operator applied the
LiDAR remap change to A's sample-sensor-kit launch source:

```text
/home/dev/autoware/src/launcher/autoware_launch/sensor_kit/sample_sensor_kit_launch/common_sensor_launch/launch/nebula_node_container.launch.py
```

The approved command added `import os` and changed the input remapping to:

```python
("input", os.environ.get("DRIVEGUARD_LIDAR_INPUT", "pointcloud_raw_ex")),
```

The terminal output reported an original-file backup under
`/workspace/driveguard-results/patch-backups/`. The operator then confirmed that
the installed launch path resolved to the source and displayed the patched
input through the installed file. The first A baseline (`recorded-a-full-002`)
predated this edit; the selected replacement A baseline followed it.

This context comes from the operator's terminal output in the session. An exact
source diff/hash receipt was not included in the downloaded run archives. Do
not present this note as an independently captured runtime tree or image digest.

A's `versions.autoware_patches` still lists only two environment patch files;
B's lists the LiDAR patch as a third file. That is a **reported inventory
difference**, not proof the remap remained absent from A during the selected
replacement baseline or fault run. The original JSON inventories are preserved
unchanged. A's fault result reports dropped scans and its runner log reports
fault start/end; the harness checks raw-topic wiring before engagement.

For future runs, capture manual source diffs and installed launch-file hashes
alongside the run evidence so applied runtime state is represented directly.
