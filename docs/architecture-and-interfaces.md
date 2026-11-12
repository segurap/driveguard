# DriveGuard architecture and interface design

**Status:** Initial design for the Robot Operating System 2 (ROS 2) Humble minimum viable product (MVP)<br>
**Reference:** [DriveGuard Phase 2 – Group 9](https://docs.google.com/document/d/1D9A2fnm8waam0EQWybjm04GE8AqSL2EhO0NNMvo6itw/edit)<br>
**Runtime baseline:** AWSIM (the Autoware simulator) v2.0.1, Autoware, Shinjuku map, and the pinned DriveGuard environment

## 1. System boundary and flow

DriveGuard is a test bench around AWSIM and an autonomy stack, initially Autoware. A scenario written in YAML (YAML Ain't Markup Language) selects a route, stack variant, timeout, evaluation criteria, and optional sensor faults. DriveGuard launches and coordinates the run, while the selected autonomy stack remains responsible for driving and for its own safety response. The Evaluator scores the observed vehicle behavior independently of that stack's diagnostic claims. Results use JavaScript Object Notation (JSON).

DriveGuard's Runner, fault scheduling, result format, and evaluation criteria are independent of the autonomy stack. Each stack supplies an adapter and capability profile. Autoware is the first supported integration. Stack-specific endpoint names, message types, and state codes belong in the adapter; core components use neutral operations and observations. A scenario must declare its required capabilities so unsupported combinations can be rejected before launch.

```mermaid
flowchart LR
    Y[Scenario YAML] --> R[Scenario Runner]
    R --> A[Stack Adapter]
    R --> F[Fault Injector]
    AWS[AWSIM sensors] --> F --> AW[Autonomy stack]
    A <--> AW
    AWS --> G[Independent simulator observations]
    G --> E[Evaluator]
    AW --> E
    F --> E
    R --> E --> O[Result JSON and evidence]
```

The first implementation should run one scenario per graphics processing unit (GPU) Pod using ROS 2 topics and services. Component boundaries should be explicit Python protocols and versioned configuration, so a later process split or worker queue does not change scenario semantics. No external workflow engine or message broker is required for the MVP.

## 2. Key interface points

The ROS names below are examples from the pinned AWSIM/Autoware integration, not a promise that another stack variant uses identical names. The Stack Adapter owns that mapping and checks endpoint types, publishers, subscribers, and quality of service (QoS) at startup.

### 2.1 Supported languages and integration surfaces

DriveGuard should integrate at the interfaces each system already exposes. The language of a component does not have to match the language of its peer: generated ROS 2 message and service types form the shared contract. The table distinguishes a supported integration path from an implementation choice for DriveGuard.

| System or boundary | Existing language and interface | DriveGuard implementation and handoff |
| --- | --- | --- |
| Scenario author or continuous integration (CI) job → Runner | YAML file and command-line interface (CLI); process exit status plus files for automation. | Python validates a versioned scenario schema, starts one run, and returns a run identifier (ID) and outcome. A ROS 2 action is an optional later remote-control surface, not a prerequisite. |
| AWSIM → ROS 2 graph | AWSIM is a Unity application whose ROS2ForUnity integration uses C# bindings to native ROS 2. It publishes/subscribes directly through ROS middleware; this build does not need a Robot Operating System 1 (ROS 1) bridge, a Unity Transmission Control Protocol (TCP) bridge, or a custom Hypertext Transfer Protocol (HTTP) endpoint. | Use `rclpy` (Python) for low-rate observation/control clients and `rclcpp` (C++) where point-cloud throughput requires it. Do not require a C# change for ordinary topic relaying. [AWSIM ROS 2 integration](https://autowarefoundation.github.io/AWSIM/DeveloperGuide/Layer/Common/Ros2/) |
| AWSIM ↔ selected stack | The initial Autoware integration uses typed ROS 2 Humble topics for sensors, vehicle commands, vehicle status, and `/clock`. Other stack adapters declare their supported transport and any required translation. | Keep compatible message definitions, frames, timestamps, and delivery policies at each boundary. For the ROS 2 integration, remap the selected stack's sensor subscriptions to the relay output and verify the ROS domain and QoS. [AWSIM demo interfaces](https://autowarefoundation.github.io/AWSIM/GettingStarted/DemoDetails/) |
| Runner → Stack Adapter | Neutral control operations and observations. The first implementation, `AutowareAdapter`, uses the Autoware automated-driving application programming interface (AD API), with ROS 2 service requests and status topics. | Pin each adapter's endpoint names, types, timeouts, capabilities, and expected state transitions in a versioned profile. The Autoware implementation uses `rclpy`; adapters in other languages or using other transports can implement the same neutral contract. |
| Injector → sensor path | ROS 2 typed publish/subscribe, carried by the configured Data Distribution Service (DDS) implementation through the ROS middleware (RMW) layer. The current launch scripts set `RMW_IMPLEMENTATION=rmw_cyclonedds_cpp` and use `cyclonedds.xml`. | Prototype low-rate relays in Python; benchmark light detection and ranging (LiDAR) and use C++ for that relay if latency or memory pressure requires it. DDS is transport, not a second application protocol to implement for the MVP. [ROS 2 middleware overview](https://github.com/ros2/ros2_documentation/blob/humble/source/Concepts/Advanced/About-Middleware-Implementations.rst) |
| Collector/Evaluator → artifacts | ROS 2 subscriptions on input; JSON files and optional rosbag/video on output. | Collect with Python ROS clients, then score saved, timestamped observations in ordinary Python so results can be replayed without the simulator. |
| Future non-ROS simulator or stack | No direct compatibility is assumed. | Write a simulator translator or stack adapter that maps its native protocol and types to DriveGuard's neutral models. Name the native protocol, units, frames, clock, and loss behavior in that adapter's profile; do not silently treat a TCP, HTTP, or raw DDS feed as a ROS 2 topic. |

**Where to extend AWSIM.** Normal sensor and vehicle integration uses its published/subscribed ROS 2 topics. If the pinned binary has no independent ego pose or collision output, the proposed read-only truth publisher requires an AWSIM/Unity C# extension or another verified simulator-owned interface; a Python subscriber cannot create simulator ground truth from Autoware localization. Adding a custom ROS message inside Unity also requires ROS2ForUnity message bindings/native libraries, so prefer an already generated standard or Autoware message type where its semantics fit. These are implementation changes to validate against the pinned AWSIM v2.0.1 build, not existing DriveGuard features. [AWSIM custom-message instructions](https://autowarefoundation.github.io/AWSIM/DeveloperGuide/Layer/Common/Ros2/)

**Versioned endpoint profile.** For each stack variant, record its transport, supported capabilities, endpoint names and types, expected frames, clock policy, and freshness limits. For a ROS 2 adapter, also record the distribution, `RMW_IMPLEMENTATION`, `ROS_DOMAIN_ID`, source and destination topic names, fully qualified message/service types, publishers and subscribers, and offered/requested QoS. Record action names only when an action is actually implemented. Use `ros2 topic list -t`, `ros2 topic info -v <topic>`, `ros2 service list -t`, and `ros2 interface show <type>` in the running ROS 2 image; verify a live sample and the receiving node's subscription before calling an endpoint supported. Profiles should fail validation when an installed type or endpoint differs instead of guessing from newer upstream documentation.

| Boundary | Interface and high-level behavior | Design contract |
| --- | --- | --- |
| Operator/CI → Runner | `run_scenario(scenario.yaml, stack_variant)` CLI, later an optional ROS 2 action. YAML supplies scenario ID, initial pose, destination, timeouts, fault schedule, and pass criteria. | Validate schema and ranges before launching; assign a unique run ID and persist the resolved configuration. |
| Runner → AWSIM | Process lifecycle plus `/clock`, camera, LiDAR, Global Navigation Satellite System (GNSS), and vehicle observation topics. AWSIM supplies the simulated world and sensors; a GPU-backed virtual display can run without Virtual Network Computing (VNC). | Wait for live data rather than a process ID alone; record the simulator version, map, model assets, and seed. |
| AWSIM → Fault Injector → stack | ROS 2 sensor topics such as `/sensing/lidar/top/pointcloud_raw_ex`, `/sensing/gnss/pose_with_covariance`, and `/sensing/camera/traffic_light/image_raw`. The injector republishes to stack-facing names after applying a scheduled dropout, loss, or delay. | Use distinct raw and injected topic names and remap stack subscriptions; never allow a parallel unfaulted publisher to bypass the injector. Preserve message type, frame, timestamp policy, and compatible QoS. |
| Runner → Stack Adapter | Stack-neutral operations: `initialize_pose`, `set_route`, `engage`, `request_stop`, `get_state`, and `abort`. Each adapter translates these into the selected stack's control and observation interfaces. `AutowareAdapter` uses AD API services and ROS 2 subscriptions. | Return typed success/error results with timeout and observed acknowledgment; the runner must not embed stack-specific message types. |
| Stack Adapter ↔ Autoware | Examples include `/api/routing/set_route_points`, `/api/routing/state`, `/api/operation_mode/state`, and localization state. Initial-pose, engage, and stop service names and request types must be discovered and pinned against the installed Autoware release. | A service response alone is insufficient: verify route acceptance, localization readiness, autonomous mode, and vehicle motion/status through observed state. |
| AWSIM and stack → Evaluator | Independent simulator vehicle pose, speed, and collision observations are primary evidence. Stack trajectories, diagnostics, operation mode, and available safety-state observations are secondary evidence. Autoware's `/system/fail_safe/mrm_state` (minimal risk maneuver state) is one example. | Never use an injected GNSS or stack localization stream as the sole ground truth. Safety-state observations are optional adapter capabilities; require them only when the scenario needs them. If required simulator truth is unavailable, add a read-only simulator adapter or mark the run `INVALID`. |
| Injector → Runner/Evaluator | Fault lifecycle events: requested onset, actual onset, actual removal, target topic, parameters, and message counts. | Timestamp with both simulation time and monotonic wall time; identify missed schedules and delivery failures explicitly. |
| Runner/Evaluator → artifacts | For PR evidence, commit `results/<UTC timestamp>_<scenario>/` containing `scenario.yaml`, `result.json`, and `logs/awsim.log` plus `logs/<stack>.log` (for example, `autoware.log`). Include optional `readiness.json` when generated. The timestamp uses `YYYYMMDDTHHMMSSZ`; `<scenario>` is the YAML `name:` value. | Use the same run ID in the directory and result. Record the stack name and selected configuration in `result.json` and the PR summary, alongside the run path, scenario, verdict, mode, and notes. CI checks submitted results and logs for structural errors, inconsistencies, and unexpected issues using scenario-aware rules; reviewers investigate findings and assess the outcome. Evidence submission relies on the honor system; no commit-hash or tree-hash comparison is required. [Output and timestamp details](DriveGuard_GPU_CI_Headless_Execution_Design.md#submitted-evidence-directory-structure) |

### 2.2 ROS 2 transport, topic relay, and sensor data

ROS 2 is the communication fabric for this bench. A node publishes a typed message on a **topic**; any compatible subscriber can receive the stream. Services handle bounded request/response operations such as setting a route, while actions are useful for longer operations that need feedback or cancellation. Under the pinned environment, AWSIM, Autoware, and DriveGuard must share the same ROS domain and compatible DDS/RMW and QoS settings. There is no central topic broker to start. [ROS 2 interface concepts](https://github.com/ros2/ros2_documentation/blob/humble/source/Concepts/Basic/About-Interfaces.rst) · [Topics, services, and actions](https://github.com/ros2/ros2_documentation/blob/rolling/source/ROS-Framework/Interfaces-Topics-Services-Actions.rst)

```mermaid
flowchart LR
    U["AWSIM Unity<br/>ROS 2 for Unity node"] -->|"raw sensor topics<br/>DDS"| T["DriveGuard sensor relay<br/>fault plugins"]
    U -->|"/clock and vehicle status"| AW["Selected stack<br/>ROS 2 integration"]
    T -->|"injected sensor topics<br/>same message types"| AW
    U -->|"raw evidence tap"| C["Collector / Evaluator"]
    T -->|"delivery and fault events"| C
    AW -->|"state and diagnostics"| C
```

**What “topic bridge” means here.** AWSIM embeds a ROS 2 node through ROS2ForUnity and publishes ROS messages into DDS itself; a ROS 1 bridge or Unity TCP bridge is not needed. DriveGuard's proposed bridge is an **interposing relay**: it subscribes to an AWSIM raw topic, optionally applies a fault, and republishes to a distinct stack-facing topic. The selected stack's input is remapped or configured to consume only the relay output. The relay has an explicit raw input, injected output, message type, QoS profile, and enabled fault policy per sensor. That wiring must be checked from the actual ROS graph, including subscriber counts and the absence of an unfaulted path, before a fault run is valid. [AWSIM ROS 2 integration](https://autowarefoundation.github.io/AWSIM/DeveloperGuide/Layer/Common/Ros2/)

| Sensor path in the AWSIM demo | Message/interface | Relay and validation rule |
| --- | --- | --- |
| `/sensing/lidar/top/pointcloud_raw` and `/sensing/lidar/top/pointcloud_raw_ex` | `sensor_msgs/msg/PointCloud2`; verify the field layout of each output in the pinned build. | Select the input actually used by the pinned Autoware launch. Preserve the selected layout and `fields`, `point_step`, `row_step`, dimensions, data length, endianness, stamp, and frame; check that `row_step` and payload are internally consistent. LiDAR dropout suppresses complete messages, not bytes in a cloud. |
| `/sensing/camera/traffic_light/image_raw` plus its `camera_info` | `sensor_msgs/msg/Image` and `CameraInfo`. | Keep image encoding, size, stride, frame, and calibration consistent. Relay both streams if the camera is faulted or remapped; otherwise Autoware may pair an injected image with incompatible calibration. Record frame age and traffic-signal output freshness. |
| `/sensing/gnss/pose_with_covariance` | `geometry_msgs/msg/PoseWithCovarianceStamped`. | Preserve pose frame and covariance; a GNSS-loss fault drops the stack-facing copy. Do not use this potentially faulted stream as independent evaluator truth. |
| `/sensing/imu/tamagawa/imu_raw` | `sensor_msgs/msg/Imu` (inertial measurement unit, IMU). | Preserve units, covariance, frame, and timestamps. Monitor it even when the first MVP faults target only LiDAR and GNSS. |

The topic names and typical rates are documented for the AWSIM demo; the installed AWSIM v2.0.1 build and Autoware launch are authoritative for **actual** publishers, types, rates, and consumers. In the current environment, `autoware_LTerm2` waits for `/sensing/lidar/top/pointcloud_raw` before launching `e2e_simulator.launch.xml`; that readiness check says a publisher exists, not that the stack consumes the intended point-cloud variant. Record `ros2 topic info -v`, `ros2 topic hz`, and endpoint types for both LiDAR variants during the first integration spike. [AWSIM demo topic catalog](https://autowarefoundation.github.io/AWSIM/GettingStarted/DemoDetails/)

**Translation boundary.** A normal pass-through relay should not reinterpret sensor values: preserve the ROS message type, header timestamp, `frame_id`, coordinate convention, and payload. AWSIM's ROS publisher is responsible for its Unity-to-ROS coordinate conversion. If a future simulator uses another schema, implement a simulator-specific translator before the relay and test field units, transforms, and time semantics there. DriveGuard's *stack* translation is separate: the Stack Adapter turns neutral pose, route, and status models into that stack's ROS request and state types. This keeps fault plugins focused on transport behavior and avoids mixing semantic conversion with a dropout or delay.

**Delivery, time, and observability.** Sensor publishers commonly use best-effort QoS with a shallow queue; a reliable subscriber requesting guarantees the publisher cannot offer may receive nothing. Discover offered and requested QoS and set relay input/output profiles to match their respective peers. Use message header stamps and `/clock` for scenario timing, and monotonic wall time for startup/hang watchdogs. A delay fault should record both original acquisition time and actual release time; do not silently restamp unless the fault definition explicitly calls for that. Measure raw rate, forwarded rate, age, drops, queue depth/overflow, and per-message relay latency. Validate ROS transform (`tf`) connectivity from each sensor frame through the vehicle and map frames before attributing localization failure to the sensor. [ROS 2 QoS settings](https://github.com/ros2/ros2_documentation/blob/humble/source/Concepts/Intermediate/About-Quality-of-Service-Settings.rst)

### 2.3 AWSIM simulator boundary and initial Autoware integration

AWSIM owns the scene, ego-vehicle physics, traffic actors and signals, simulated sensors, and simulation clock. In this setup, the Unity process runs on a GPU-backed display; VNC is optional because it is only a viewer for that display. The existing launch scripts start the AWSIM binary first, wait for LiDAR publication, and then launch Autoware with `vehicle_model:=sample_vehicle` and `sensor_model:=awsim_sensor_kit`. The camera topic can be recorded independently as Moving Picture Experts Group (MPEG)-4 Part 14 (MP4) video or Portable Network Graphics (PNG) images with `scripts/record_ros_camera.py`. [AWSIM quick-start integration](https://autowarefoundation.github.io/AWSIM/GettingStarted/QuickStartDemo/) · local `driveguard-env/docs/headless-run.md` runbook

**Concrete simulator interfaces to probe.** The AWSIM demo documentation lists `/control/command/control_cmd` and gear/light/emergency command topics as inputs, `/clock` and `/vehicle/status/*` as outputs, and `input/control_mode_request` as a control-mode service. It also lists `/awsim/ground_truth/vehicle/pose` as a possible independent pose source. Probe these names and their exact types, frames, and QoS in the pinned v2.0.1 binary before adding them to the adapter profile; the currently documented demo may differ from that binary. The pose topic alone does not establish collision ground truth. The Runner should observe command and status topics but leave vehicle commands to Autoware, except for a separately recorded operator abort through the adapter. [AWSIM demo topic and service catalog](https://autowarefoundation.github.io/AWSIM/GettingStarted/DemoDetails/)

**Scene and seed configuration.** The AWSIM demo documents a launch-time JSON file passed with `--json_path` for time scale, time source, traffic seed/count, and ego pose. The current `autoware_LTerm1` forwards arguments to the binary, so a scenario-specific configuration file is a plausible runner interface after verifying that the pinned Lightweight binary accepts this option and the requested fields. Keep this simulator JSON separate from DriveGuard's YAML scenario; save the resolved simulator configuration in the run directory and reference it from `result.json`. Do not claim runtime scene, traffic, or pose changes through a ROS 2 service until the pinned graph exposes one. [AWSIM demo JSON configuration](https://autowarefoundation.github.io/AWSIM/GettingStarted/DemoDetails/)

```mermaid
flowchart LR
    S["Scene, traffic and<br/>vehicle physics"] --> L["LiDAR, camera,<br/>GNSS, IMU"]
    S --> V["Ego state and<br/>simulator clock"]
    L --> R["AWSIM ROS 2 node"]
    V --> R
    R -->|"sensor streams"| F["DriveGuard relay"] -->|"stack-facing streams"| A[Selected autonomy stack]
    A -->|"control / gear / lights"| R
    R -->|"vehicle status"| A
    V -.->|"read-only truth interface"| E[Evaluator]
```

The production integration should use AWSIM's ROS 2 topics and vehicle-command subscriptions rather than changing simulator internals. Autoware produces control commands, AWSIM applies them to its ego vehicle, and AWSIM returns vehicle status and fresh sensor data. The scenario runner owns process startup, map/scene selection, readiness, and shutdown; route and autonomous-mode commands go through the Stack Adapter. AWSIM's documented demo includes `/clock`, LiDAR, traffic-light camera, GNSS, IMU, control input, and vehicle status; exact command names/types must be pinned from the installed graph before an adapter relies on them. [AWSIM demo ROS 2 interfaces](https://autowarefoundation.github.io/AWSIM/GettingStarted/DemoDetails/)

**Startup contract and failure evidence.** Wait for live `/clock` advancement and fresh LiDAR and camera messages, not merely the Unity process or a topic name in discovery. Capture Unity standard output and standard error, ROS graph snapshots, topic rates, QoS, GPU and central processing unit (CPU) load, and the first malformed or stale sensor sample. The LiDAR path warrants a `PointCloud2` layout check and separate raw-versus-stack-facing rate and age measurements, because a visible AWSIM window does not prove valid LiDAR delivery. The current environment's `autoware_LTerm2` deliberately disables an unused physical Velodyne driver; that change does not repair AWSIM's simulated LiDAR publisher or Autoware's point-cloud processing. Traffic-light readiness similarly requires current camera frames and Autoware traffic-signal output, not just one completed TensorRT engine build.

**Ground truth and repeatability.** The Evaluator needs simulator-owned ego pose, speed, and ideally collision or out-of-bounds events, observed outside any injected sensor path. Check the documented `/awsim/ground_truth/vehicle/pose` in the pinned build and verify that its publisher is AWSIM, not a localization node. If pose, speed, or collision evidence is missing, add a small read-only AWSIM publisher or other verified simulator-owned interface for the missing fields; record its frame and clock semantics. Do not infer truth solely from Autoware localization, GNSS, or control commands. Record available version and environment information in `result.json`, including scene/map identifiers, simulator version, and asset versions. Preserve the scenario and configuration files, including initial pose and random seed where supported, in the run directory. If a required truth signal is missing, report `INVALID` for the affected metric instead of treating estimated pose as truth.

### 2.4 Autoware boundary and replaceable stack integration

Autoware is the first concrete stack integration. It consumes the selected sensor streams, localizes the ego vehicle, plans a route and trajectory, controls the vehicle, and reports operation and safety state. Its AD API is the preferred control surface for `AutowareAdapter`: the runner requests initialization, route setting, autonomous mode, and abort through the neutral adapter contract, while ROS topic subscriptions supply observed status. The adapter should treat a service's accepted response as the start of a transition; it waits for the corresponding state and reports rejection, timeout, or stale observation distinctly. Other stack adapters map the same neutral contract to their own interfaces. [Autoware routing API](https://autowarefoundation.github.io/autoware_core/main/api/autoware_default_adapi/document/routing/) · [Autoware operation-mode API](https://autowarefoundation.github.io/autoware.universe_planning/pr-5562/system/default_ad_api/document/operation-mode/)

```mermaid
flowchart LR
    R[Scenario Runner] --> I["StackAdapter<br/>neutral contract"]
    I --> AA["AutowareAdapter<br/>API + ROS mapping"]
    I -.-> XA["OtherStackAdapter<br/>future"]
    AA -->|"pose / route / mode services"| AD["Autoware AD API"]
    AD --> P["Localization → perception<br/>→ planning → control"]
    F["Injected sensor topics"] --> P
    P -->|"vehicle commands"| S[AWSIM]
    P -->|"state / diagnostics / MRM"| AA
    P -->|"read-only evidence"| E[Evaluator]
```

| Neutral adapter operation or observation | Autoware integration in the pinned stack | Completion check |
| --- | --- | --- |
| `initialize_pose(pose)` | Map the scenario pose into the installed localization initialization API and required frame. Discover/pin the exact service name and request type. | Initialization/localization state becomes ready and pose is fresh. |
| `set_route(goal, waypoints)` | Use the AD API route service; the current runs used `/api/routing/set_route_points`. Convert the neutral map-frame goal and heading to its request type. | `/api/routing/state` shows an accepted route and the route endpoint matches the request within tolerance. |
| `engage()` | Call the installed operation-mode/change-to-autonomous API after route and localization readiness. | `/api/operation_mode/state` reaches autonomous and control feedback indicates the vehicle is enabled; observe actual motion separately. |
| `request_stop(reason)` / `abort()` | Invoke the installed safe-stop or mode-change capability for an operator abort; do not let the Evaluator drive this path. | Observe operation-mode, vehicle-speed, and MRM/safety state; record whether stop completed. |
| `get_state()` / `subscribe_events()` | Normalize route, localization, operation mode, vehicle speed, traffic signals, diagnostics, and `/system/fail_safe/mrm_state`. | Each value carries source, ROS stamp, reception time, freshness, and raw state/code. |

The currently observed monitoring topics include `/localization/kinematic_state`, `/vehicle/status/velocity_status`, `/perception/traffic_light_recognition/traffic_signals`, and `/planning/planning_factors/traffic_light`. The exact localization, engage, and stop service names/types are **version-specific open items**; discover them with `ros2 service list -t`, `ros2 interface show`, and the pinned package definitions, then store them in a versioned adapter profile. Likewise verify the control-command and vehicle-status topics at the AWSIM boundary. A route in `SET` state alone does not mean the vehicle is in autonomous control, and autonomous mode alone does not prove it is moving toward the goal.

To make Autoware swappable, put a small `StackAdapter` protocol and neutral data models in DriveGuard core: `Pose`, `Route`, `StackState`, `Health`, `CommandResult`, and timestamped events. Keep Autoware message imports, endpoint names, status enums, frame conversions, and QoS inside `AutowareAdapter` and a pinned mapping file. Require each implementation to declare capabilities (pose initialization, routing, autonomous engage, stop, diagnostics), then reject a scenario that needs an unsupported capability before launch. Keep the sensor-relay input contract and evaluator evidence schema independent of the stack; a different stack can supply its own transport/translation adapter while the runner, fault schedule, and scoring remain the same. Exercise the seam with adapter contract tests using recorded service responses and state transitions, including rejection, stale state, and a route that never results in motion.

### Timing, readiness, and safety rules

- Use `/clock` as the scenario clock and monotonic wall time for startup and hang watchdogs. Record both, because simulation can pause or run slower than real time.
- Start AWSIM and verify the sensors required by the scenario, then launch the selected stack. Wait for the adapter's declared readiness conditions, including localization, route services, control state, and traffic-light signals where required by the scenario and supported by the profile. For the Autoware baseline, verify detector/classifier readiness as described in section 2.3.
- Route and engage through the Stack Adapter only after readiness checks pass. Verify resulting state transitions and observe motion before scheduling a drive-relative fault.
- The injector must fail closed: if wiring or activation is uncertain, mark the fault test `INVALID` rather than claiming a successful injection. On exit, remove active faults and preserve evidence.
- The Evaluator never commands a safe stop to improve a score. An operator abort is separate: it may request a stop through the adapter, and the result records the request and observed outcome.

## 3. Key components

### 3.1 Scenario Runner

#### Summary

The Scenario Runner reads a validated YAML scenario and owns the lifecycle of one test run. It checks environment readiness, starts AWSIM and the selected autonomy stack in order, initializes the stack, sets the route, engages, and schedules optional faults. It monitors progress, timeout, abort, and process health while collecting a complete event timeline. It delegates stack-specific calls and scoring so the orchestration logic remains reusable across stack variants.

#### Implementation options

1. **Python CLI and `rclpy` state machine (recommended for MVP):** One process coordinates launch subprocesses, ROS clients/subscriptions, deadlines, and artifact writers. It is easy to test with fake adapters and adequate for one GPU run at a time.
2. **ROS 2 action server with lifecycle nodes:** Adds remote start/cancel and progress feedback while retaining ROS-native control. This is useful when a dashboard or CI controller must manage a long-running Pod, but increases node-state and cancellation complexity.
3. **External workflow workers and queue:** Separates scheduling from GPU execution for many Pods and users. Adopt only when distributed concurrency, retry policy, and tenancy require it; keep the per-Pod runner contract unchanged.

#### Priority requirements

- **Functional:** Parse and schema-validate scenario ID, poses, route, variant, timeout, seed, fault schedule, and evaluation criteria before allocating GPU work.
- **Functional:** Enforce the launch sequence and readiness gates using observed ROS data and bounded service/process timeouts.
- **Functional:** Support baseline and fault runs, operator abort, completion, timeout, and infrastructure-error termination with explicit reason codes.
- **Functional:** Emit lifecycle/fault events and a unique run ID; always invoke fault cleanup and preserve partial evidence on failure.
- **Non-functional:** Make execution reproducible by recording resolved inputs, software revisions, container digest, map/model versions, and random seed.
- **Non-functional:** Isolate a failed run so the next run can start without stale ROS publishers, processes, or injected faults.

### 3.2 Stack Adapter

#### Summary

The Stack Adapter exposes a small stack-neutral control and observation interface to the Runner and Evaluator. Its Autoware implementation maps pose initialization, routing, engage, stop requests, and status reads to the installed AD API and ROS topics. It confirms state transitions from observations rather than trusting a successful service response alone. Other autonomy stacks can supply a new adapter without changing scenario parsing, fault scheduling, or scoring logic.

#### Implementation options

1. **Python protocol plus Autoware `rclpy` implementation (recommended):** Define typed methods and event models in a core package, with ROS names and timeouts in a variant-specific config file. This gives a clean seam for mocks and a second adapter.
2. **Standalone ROS 2 adapter node:** Expose normalized actions/services and status topics to an out-of-process Runner. This improves process isolation and remote reuse, at the cost of another protocol and serialization boundary.

#### Priority requirements

- **Functional:** Declare capabilities for pose initialization, routing, autonomy engagement, abort stop, and route/operation/localization observations through stable typed methods; reject scenarios that require an unsupported capability.
- **Functional:** Validate endpoint availability, observation freshness, data types, and delivery policies before declaring the stack ready; use service, topic, and QoS checks for ROS 2 adapters.
- **Functional:** Confirm each command by observed state transition and report timeout, rejection, and unavailable endpoints distinctly.
- **Functional:** Expose normalized diagnostics and safety-state observations where supported, with Autoware diagnostics and MRM state as initial examples. Preserve source-specific details as supplemental evidence without turning them into primary truth metrics.
- **Non-functional:** Keep all stack-specific imports, endpoint names, message types, and version differences outside the DriveGuard core; Autoware-specific code belongs in `AutowareAdapter` and its profile.
- **Non-functional:** Allow pinned stack configurations, including different autonomy stacks, to run the same supported scenario with their mappings and capabilities recorded.

### 3.3 Fault Injector

The detailed lifecycle, timing, wiring and verification contract for LiDAR dropout, GNSS loss and message delay is in [Fault injection design](fault-injection-design.md).

#### Summary

The Fault Injector sits on selected sensor paths between AWSIM and the stack so a fault changes data the stack actually consumes. It applies a scenario's timed LiDAR dropout, GNSS loss, or message delay and emits the actual activation and removal times. Raw and injected streams remain separately identifiable for audit and debugging. It does not alter AWSIM or the selected stack's source and restores normal forwarding when a fault ends or the run aborts.

#### Implementation options

1. **`rclpy` relay with one plugin per fault (recommended prototype):** Straightforward scheduling and validation for GNSS and low-rate streams. Benchmark LiDAR throughput and latency before accepting it as the production path.
2. **`rclcpp` relay for high-rate or large messages:** Offers tighter latency and bounded allocation for LiDAR point clouds, while preserving the same fault-control contract and event schema.
3. **DDS or transport proxy:** Can intercept a wider set of topics without per-message ROS code, but complicates type/QoS handling and auditability. Consider only if topic relays cannot meet measured performance targets.

#### Priority requirements

- **Functional:** Implement LiDAR dropout, GNSS loss, and configurable added delay with explicit target, start condition, duration, and parameters.
- **Functional:** Guarantee that the stack subscribes to the injected path and that no unfaulted raw publisher reaches that input during a test.
- **Functional:** Record requested and actual fault onset/removal, message counts, and any activation or forwarding error.
- **Functional:** Deactivate faults on timeout, abort, process exit, or exception; reject unsupported target/message combinations.
- **Non-functional:** Preserve valid ROS message framing and compatible QoS, and measure added latency in the no-fault pass-through case.
- **Non-functional:** Target no more than 100 ms onset error initially, then calibrate the threshold with repeated runs and the selected GPU host.

### 3.4 Evaluator

#### Summary

The Evaluator turns recorded observations into metrics and a reasoned verdict after each run. It uses independent simulator vehicle state to measure route completion, time to stop, distance traveled after a fault, and collisions where supported. It places available stack diagnostics and safety-state observations beside those measurements to reveal detection and response gaps without treating the stack's claims as ground truth. It distinguishes a failed safety outcome from invalid evidence or an operator-aborted test.

#### Implementation options

1. **Hybrid live collector and offline pure-Python scorer (recommended):** A lightweight ROS subscriber records timestamped evidence; deterministic functions score it after the run. This keeps scoring testable without AWSIM and supports later re-evaluation with new criteria.
2. **Streaming `rclpy` evaluator:** Calculates metrics and verdict candidates while the vehicle drives, enabling early test termination. It needs careful handling of delayed/out-of-order events and replay determinism.
3. **Rosbag-first batch evaluator:** Replays recorded topics into an offline pipeline for strong auditability and variant comparison. Storage and replay time grow with camera and LiDAR rates, so select topics deliberately.

#### Priority requirements

- **Functional:** Compute route completion, post-fault stopping time and distance, collision/out-of-bounds where observable, and relevant fault-detection delay with units.
- **Functional:** Score from independent simulator observations; label stack localization, diagnostics, and available safety state as corroborating evidence. Autoware's MRM topic is an example; the core does not require that topic or message type.
- **Functional:** Produce `PASSED`, `FAILED`, `ABORTED`, or `INVALID` with explicit criteria, thresholds, unavailable metrics, and explanation.
- **Functional:** Compare runs from two stack configurations only when scenario, map, seed, fault settings, and measurement sources are equivalent.
- **Non-functional:** Use one documented clock policy, retain raw timestamps, and make scoring deterministic and unit-testable from saved evidence.
- **Non-functional:** Write schema-valid `result.json` atomically and preserve the scenario and process logs in the run directory. Additional provenance reports and artifact checksums are optional.

## 4. Decisions to validate in the first implementation spike

1. **Ground truth:** Confirm a simulator-owned pose/speed/collision interface in the pinned AWSIM build. Add a read-only Unity/ROS publisher if the existing topics cannot provide independent truth.
2. **Fault wiring:** Prove remapping for each selected Autoware sensor subscriber and show that a raw AWSIM publisher cannot bypass the relay.
3. **AD API mapping:** Capture the installed service names, message types, QoS, and observed state transitions for pose, route, engage, and stop in an Autoware adapter contract test.
4. **Performance:** Measure no-fault LiDAR relay latency, missed frames, CPU/GPU load, and timing error before deciding whether that path needs C++.
5. **Traffic-light readiness:** Verify all detector/classifier engines are loaded and traffic-signal messages are current before engaging routes that cross an intersection.

## Glossary

| Term | Meaning in this design |
| --- | --- |
| AD API | Automated-driving application programming interface: Autoware's ROS 2 control and status surface. |
| AWSIM | The Autoware simulator built on Unity; treated as a product name rather than an expanded acronym. |
| CI / CLI | Continuous integration / command-line interface. |
| CPU / GPU | Central processing unit / graphics processing unit. |
| DDS / RMW | Data Distribution Service, the configured publish/subscribe middleware / ROS middleware layer that selects and exposes a DDS implementation. |
| GNSS / IMU / LiDAR | Global Navigation Satellite System / inertial measurement unit / light detection and ranging. |
| HTTP / TCP | Hypertext Transfer Protocol / Transmission Control Protocol. |
| ID | Identifier, such as a unique run ID. |
| JSON / YAML | JavaScript Object Notation / YAML Ain't Markup Language; JSON is used for machine-readable run files and AWSIM launch configuration, YAML for scenario input. |
| MPEG / MP4 / PNG | Moving Picture Experts Group / MPEG-4 Part 14 video container / Portable Network Graphics image format. |
| MRM | Minimal risk maneuver, an Autoware safety-response state. |
| MVP | Minimum viable product, the first scoped implementation. |
| QoS | Quality of service: ROS 2 delivery policies such as reliability, durability, and queue depth. |
| ROS 2 / ROS 1 | Robot Operating System 2 / its earlier major generation; the pinned integration uses ROS 2. |
| `rclpy` / `rclcpp` | ROS 2 client libraries for Python / C++. |
| `tf` | ROS transform system for coordinate frames. |
| VNC | Virtual Network Computing, the optional remote desktop viewer. |
