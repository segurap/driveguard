# Fault injection design

## Scope and contract

A run supports one fault: `lidar_dropout`, `gnss_loss`, or `message_delay`. The relay is created before the stack starts and forwards unmodified messages outside the fault window. The schedule is relative to the simulation time observed after engage. A fault is effective only when a message is actually dropped or delayed, not merely when its requested start passes. The original header and payload remain unchanged. GNSS loss applies to `/sensing/gnss/pose_with_covariance` (`geometry_msgs/msg/PoseWithCovarianceStamped`); LiDAR uses `/sensing/lidar/top/pointcloud_raw_ex` (`sensor_msgs/msg/PointCloud2`). The delay target is explicitly selected from these two streams.

Each implementation follows the same lifecycle: construct the interposing relay, verify input and output graph wiring, arm once with the engage simulation time, process messages and clock ticks, report evidence, and close idempotently on every exit. A shared fault policy owns timing, counters and the delay queue; the ROS relay owns publishers, subscriptions and graph inspection. Publication is serialized with policy updates to preserve message order; a publisher error invalidates the run. The planned interval is half-open `[engage + start_after_s, start + duration_s)`. Message arrival simulation time, not the sensor header, determines activation and delay, so stale or out-of-order headers cannot shift the schedule. A delay holds messages until arrival simulation time plus `delay_s`, in arrival order; the header is never restamped. At scheduled removal, queued messages remain subject to their original release deadlines, and new messages must not overtake them. Cleanup discards any remaining queued messages and records the count; it never releases stale data after shutdown.

The relay records the requested window, first actual affected message, last affected message, first normal forwarding after removal, simulation and monotonic wall times, counts, pending/overflow/discard counts, and a removal reason. A clock advancing past the window without affected messages is a missed injection, not a successful fault. If the run ends before removal, cleanup records early removal. A bounded queue fails the run on overflow rather than silently producing a different fault. Clock regression is an error. Paused simulation pauses scheduled release; wall time is used for observation and watchdogs, not to advance the fault.

## Components and extension points

```mermaid
flowchart LR
    S[Scenario YAML] --> V[Schema validation and fault registry]
    V --> R[Scenario runner]
    R -->|arm, close, report| F[Fault controller]
    C[Simulation clock] --> F
    C --> T[ROS relay]
    RAW[Simulator raw sensor topic] --> T
    T -->|process and tick| F
    F --> P[Fault policy]
    P -->|forward, drop, or queue| T
    T --> OUT[Stack-facing injected topic]
    G[ROS graph and wiring checks] --> R
    F --> E[Fault timing and counts]
    E --> RESULT[Run result and evaluator]
    OBS[Simulator observations] --> RESULT
```

The runner owns the controller's lifetime. A target adapter declares the input and output topic names, ROS message type and QoS, and verifies the stack's routing. It must not choose the fault's behavior. A policy transforms delivery behavior without importing ROS or interpreting sensor payloads. A registry maps validated scenario types and targets to supported adapters and policies; an unknown combination is rejected before launch. This separates adding a behavior from adding a sensor, while allowing a policy to reject an incompatible target.

The intended interfaces are shown below; they describe the extension contract rather than claiming the current runner implements it:

```python
class FaultPolicy(Protocol):
    def arm(self, engage_sim_s: float) -> None: ...
    def process(self, message: object, sim_s: float, monotonic_s: float) -> list[object]: ...
    def tick(self, sim_s: float, monotonic_s: float) -> list[object]: ...
    def report(self) -> dict: ...
    def close(self, sim_s: float, monotonic_s: float) -> None: ...

class SensorTarget(Protocol):
    input_topic: str
    output_topic: str
    message_type: type
    def verify_wiring(self) -> None: ...
    def start_relay(self, policy: FaultPolicy) -> None: ...
    def close(self) -> None: ...

class FaultController(Protocol):
    def arm(self, engage_sim_s: float) -> None: ...
    def report(self) -> dict: ...
    def close(self) -> None: ...
```

A new fault supplies validated parameters, a policy implementing the lifecycle, and tests for timing, errors and cleanup. A new sensor target supplies its message type, topics, compatible QoS and a stack-specific remapping and graph verification strategy. Register only explicitly supported pairs. Policy calls and publication are serialized by the relay so later callbacks cannot overtake earlier messages. `close` stops callbacks and disposes ROS resources after policy cleanup. Adapters must propagate asynchronous callback errors to the runner so a failed injection cannot be scored as a pass.

## Interface and scenario configuration

The transport-independent policy contract is `arm(engage_sim_s)`, `process(message, sim_s, monotonic_s) -> messages`, `tick(sim_s, monotonic_s) -> messages`, `report()`, and `close(sim_s, monotonic_s)`. A ROS adapter serializes policy access and publication to preserve message order. `tick` runs on simulation clock updates even when sensor traffic stops, so removal and delayed releases do not depend on a later sensor message. The owner catches policy and publish errors, marks the run invalid, and closes the relay in `finally`. `close` is idempotent. A policy instance is single-run and cannot be rearmed.

All three scenario types have `start_after_s` and `duration_s` in simulation seconds after engage. `message_delay` also requires a positive `delay_s` and an explicit `target` (`lidar` or `gnss`); queue capacity is bounded and validated. The current `max_time_to_stop_s` criterion remains optional in the proposed design for scenarios where stopping is a justified outcome. A future schema must distinguish it from successful fault application itself. Reject non-finite timing values, unsupported combinations, multiple faults until composition is defined, and a delay exceeding the configured resource bound. Existing LiDAR YAML remains compatible.

The runner uses the clock-driven policy relay for GNSS loss and message delay. The existing LiDAR dropout retains its original header-stamp implementation and report for compatibility. ROS graph checks reject a raw bypass, an absent input publisher or output consumer, and extra output publishers. For GNSS, an included patch makes the pinned launch read the `DRIVEGUARD_GNSS_INPUT` environment variable; the runner sets it in launch mode. The deployment must apply and build the patch, and attach mode must configure the mapping externally. The pinned mapping feeds pose initialization and does not establish continuous GNSS use during driving; other consumers must also be remapped. Real ROS/AWSIM/Autoware integration and QoS remain to be verified in the target environment.

## Wiring and validity

The stack must consume only the relay output and no unfaulted copy of the target stream. Verify the live ROS graph, expected message types, compatible QoS, a raw publisher, the intended stack-side subscriber, and absence of raw bypass before arming. Do not confuse the runner's own independent AWSIM observation subscriptions with stack consumers. A missing or ambiguous mapping is a setup error, including attach mode unless the already-running stack is explicitly wired and verified. The existing LiDAR launch patch is specific to LiDAR. GNSS remapping must be implemented and verified against the pinned Autoware launch before GNSS fault runs are accepted; do not infer success from a relay publishing to an unused topic. Delay on either target has the same wiring requirements as loss on that target.

## Scoring and evidence

Record planned and observed times independently in `result.json`. Stop-based scoring is an explicit scenario criterion, measured from first actual effect using simulator-owned observations. GNSS loss or delay does not universally imply a required stop; thresholds must be scenario-specific. A missing effect, failed wiring, queue overflow, interrupted run, or insufficient observations cannot count as a passing fault test. Faults must be removed on normal completion, timeout, exceptions, and interruption, with cleanup evidence saved even if another shutdown operation fails. Verify that the GNSS stream used for scoring remains independent of the injected path; the current simulator pose proxy is not a fully independent ground-truth source and must be identified as such.

## Verification

Unit tests cover each fault, pre-window pass-through, exact boundaries, first effect, release order, queue limits, paused/regressing clock, early cleanup, repeated cleanup and a missed activation. ROS integration tests must additionally verify graph bypass checks, endpoint types/QoS, real activation/removal timing, GNSS remapping, and cleanup after interruption. GPU-backed AWSIM/Autoware tests are required to establish real sensor rates, delay accuracy and a safe scoring threshold. Until that wiring is proven, new GNSS and delay scenarios must fail closed rather than report a valid test.
