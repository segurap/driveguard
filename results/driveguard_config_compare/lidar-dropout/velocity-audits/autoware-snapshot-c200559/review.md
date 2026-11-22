# autoware-snapshot-c200559 pre-fault velocity review

Already at/below the scoring stop threshold for the sampled second before fault onset.

- Fault onset: 256.889817963 simulated seconds (first reported dropped scan).
- Stop threshold: 0.1 m/s; scored stop time: 0.02 s.
- Last pre-fault sample: -0.020000 s relative, 0.000000 m/s.
- First post-fault sample: 0.020000 s relative, 0.000000 m/s.
- Velocity messages decoded: 12453; count matches metadata.

See `samples.csv` for every recorded velocity sample within five seconds of fault onset and `summary.json` for source hashes and sampling checks. Original scoring and evidence are unchanged. A vehicle already below threshold cannot demonstrate braking from motion.

The decoder accepts only the documented CDR1 VelocityReport layout and rejects other layouts. Definitions: [VelocityReport](https://github.com/autowarefoundation/autoware_msgs/blob/main/autoware_vehicle_msgs/msg/VelocityReport.msg), [ROS 2 Humble Header](https://github.com/ros2/common_interfaces/blob/humble/std_msgs/msg/Header.msg).
No simulation was started; the database was decompressed to a disposable local copy.
