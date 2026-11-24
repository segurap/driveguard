# DriveGuard — Simplified GPU Execution, Quality Gates & PR Verification Design

**Project:** DriveGuard Robotics<br>
**Document type:** Simplified Implementation Design<br>
**Status:** Approved for Implementation<br>

---

## 1. Purpose & The 4 Desired Outcomes

This design establishes an efficient, reproducible test and continuous-integration workflow for DriveGuard with the selected autonomy stack to achieve the **4 Desired Outcomes**. Autoware with AWSIM is the initial environment profile; each additional stack supplies its own adapter, dependencies, and capability profile.

1. **GPU Runner Baseline:** Standardized, containerized DriveGuard execution with AWSIM and the selected autonomy stack on either a **Cloud GPU instance with a supported NVIDIA GPU** or a **supported local NVIDIA GPU host**, using the same pinned environment profile.
2. **Language-Aware Quality Checks:** Fast, automated unit, lint, format, and static-analysis checks in CI for all languages in the repo (Python, C++, ROS 2 packages, YAML).
3. **Environment Readiness:** Validation of the host, GPU, container, and selected stack's interfaces before the scored drive, with a machine-readable `readiness.json` when the reporter is available.
4. **Headless Execution & Evidence:** Automated, non-interactive execution of scenarios with AWSIM and the selected stack, producing results and logs for review in the PR.

### Key Architectural Constraint: User-Submitted GPU Evidence

> [!IMPORTANT]
> **GitHub Actions cannot run GPU-enabled simulation tests** due to runner hardware and cost constraints.<br>
> GPU-enabled tests against AWSIM and the selected autonomy stack **must be run by the developer** (locally or on a Cloud GPU). A planned self-hosted GPU runner will also run a small scenario suite inside the pinned `driveguard-env` container; it adds to the submitted evidence and does not replace it. The developer commits the relevant results and logs with the PR and includes a short summary in its description. CI runs code quality checks and automated checks of submitted results and logs. Reviewers assess the scenario outcome and investigate flagged issues. CI checks that each scenario has a passing latest run. For changes to simulation files, CI requires new launch-mode evidence and checks that each newly submitted run started on or after the PR opening date in UTC. The reviewer still evaluates whether the submitted artifacts represent the reported run.

---

## 2. End-to-End Workflow Architecture

**Developer environment: Local or Cloud GPU**

```mermaid
flowchart TD
    A["Commit code changes"] --> B["Run headless simulation script"]
    B --> C["Check host and workspace"]
    C --> D["Launch headless AWSIM<br/>and selected stack"]
    D --> Q["Wait for adapter readiness"]
    Q -->|READY| E["Execute and score scenario"]
    E --> F["Write results and logs<br/>in results/"]
    F --> G["Commit run directory and push PR<br/>with simulation summary"]
```

**PR review and CI: GitHub Actions uses a standard CPU runner**

```mermaid
flowchart TD
    H["PR update"] --> I["CI: lint, format,<br/>and unit tests"]
    H --> V["CI: check submitted<br/>results and logs"]
    H --> R["Reviewer inspects simulation<br/>summary, result, and logs"]
    V --> W["Report missing evidence,<br/>inconsistencies, and log issues"]
    W --> R
    I --> N{"Quality checks pass?"}
    N -->|Yes| L["Quality checks pass"]
    N -->|No| M["Quality checks fail"]
```

---

## 3. Developer GPU Execution & Submitted Evidence (Outcome 1 & 4)

Developers execute simulation tests using a reproducible runner command backed by the selected stack's pinned environment profile. The initial profile uses an OCI container with Ubuntu, ROS 2 Humble, CUDA/TensorRT, AWSIM, and Autoware. From the repository root on the prepared GPU host, use the full suite for PR evidence:

```bash
# Full suite for PR submission
./ci/run_autoware.sh --all

# Shinjuku baseline only, for a smoke check
./ci/run_autoware.sh --scenario driveguard_scenario_runner/scenarios/shinjuku_spawn_to_lanelet136.yaml
```

For a manual Fake Autoware run, use `./ci/run_fake.sh` from the repository
root. The pytest cases define their own scenarios and write their output to
temporary directories. Use the test exit status as the result of that check.

### Submitted Evidence Directory Structure

Write one directory per run under `results/<timestamp>_<scenario>/`. Here `<scenario>` is the scenario YAML's `name:` value. Use a single `results/` directory level:

```text
results/
└── 20261029T213000Z_shinjuku_spawn_to_lanelet136/
    ├── scenario.yaml       # Copy of the scenario used for this run
    ├── result.json         # Stack/configuration, verdict, reason, metrics, versions
    ├── readiness.json      # Optional: preflight findings, when generated
    └── logs/
        ├── awsim.log       # Simulator process output
        └── <stack>.log     # Selected stack's process output; e.g. autoware.log
```

Use the selected stack's name for `<stack>`; the current Autoware integration writes `logs/autoware.log`. Record the stack name and selected configuration in `result.json`, so results from different stacks or configurations can be identified without depending on a filename.

Generate the timestamp once, when the run directory is created, using **Coordinated Universal Time (UTC)** in `YYYYMMDDTHHMMSSZ` format. The trailing `Z` means UTC (zero UTC offset); do not use the host's local timezone or a daylight-saving-time offset. Use this command on Linux or macOS:

```bash
date -u '+%Y%m%dT%H%M%SZ'
```

For example, `20261029T213000Z` means **2026-10-29 at 21:30:00 UTC**. In a shell script, capture it once with:

```bash
timestamp=$(date -u '+%Y%m%dT%H%M%SZ')
```

The timestamp comes from the host's wall clock, not simulation time. Form the run ID as `<timestamp>_<scenario>` and use that same ID in the directory and `result.json`. If that directory already exists, stop with an explicit error rather than overwriting a previous run. This UTC format is a proposed change to the current runner's local-time directory naming.

Commit the relevant run directory with the PR. Include `readiness.json` when the preflight reporter generates it; it is optional for PR evidence submission. Attach-mode artifacts may accompany the PR as supplemental evidence. Required fresh runs use launch mode and include both process logs. Large rosbags and videos can remain outside Git and be linked when useful. No additional manifest or hash file is required for this submission format.

### PR Summary

Include this short block in the PR description, using the verdict exactly as recorded in `result.json`:

```text
Simulation evidence
Run: results/20261029T213000Z_shinjuku_spawn_to_lanelet136/
Scenario: shinjuku_spawn_to_lanelet136
Stack: autoware
Stack configuration: <configuration name>
Verdict: pass
Mode: launch
Notes: Completed the route within the configured goal tolerance.
```

---

## 4. Environment Readiness Preflight (Outcome 3)

Validate host and workspace prerequisites before launching AWSIM and the selected stack, then check their live interfaces before starting the scored drive. The selected adapter defines readiness conditions and capabilities; scenarios requiring unavailable capabilities are rejected before launch. This prevents infrastructure failures from being misclassified as scenario failures:

| Level                    | Scope        | Checks                                                                                                                                                                             |
| ------------------------ | ------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **L0 — Host & GPU**      | Hardware     | NVIDIA driver loaded, CUDA accessible via `nvidia-smi`, container GPU passthrough active                                                                                           |
| **L1 — Workspace**       | Dependencies | Selected stack's dependencies and build available; scenario and map assets present. For the initial Autoware profile: ROS 2 Humble sourced and overlays built.                     |
| **L2 — Live Interfaces** | Interfaces   | Adapter reports readiness and fresh required observations. For the initial ROS 2 profile: `/clock` advancing, required sensor/status topics fresh, and control services available. |

If any check fails, abort the run. When the preflight reporter is available, write its findings to `readiness.json` in the run directory, with status `READY` or `NOT_READY`. This report is optional for PR evidence submission, as shown in section 3.

---

## 5. Headless Simulation & Outcome Classification (Outcome 4)

- **Headless Launch:** AWSIM runs on the environment profile's supported offscreen or virtual display alongside the selected autonomy stack. The initial profile requires a GPU-backed display.
- **DriveGuard Scenario Runner:** Engages vehicle, monitors route progress, and injects configured faults.
- **Watchdog:** Enforces timeouts and safety limits without masking the selected stack's responses.
- **Verdicts:**
  - `PASSED`: All criteria met, evidence complete.
  - `FAILED`: Sufficient evidence demonstrates that at least one mandatory acceptance criterion was violated. For example, the scenario's safety criterion is violated (e.g., collision, out-of-bounds, or failure to stop within the required time or distance).
  - `INVALID`: The test was interrupted or missing telemetry, dropped topics, or infrastructure disruption during run.
  - `NOT_READY`: Preflight checks failed prior to simulation.

---

## 6. GitHub Actions Quality Gates and Evidence Review (Outcome 2)

All CI steps run on standard, low-cost GitHub-hosted CPU runners on every pull request.

```mermaid
flowchart TD
    A["PR update"] --> B["Job 1: Code quality"]
    B --> D["Lint, format,<br/>and unit tests"]
    A --> C["Job 2: Submitted evidence checks"]
    C --> F["Check required files,<br/>result schema, and consistency"]
    C --> G["Scan simulator and stack logs<br/>using scenario-aware rules"]
    F --> H["Report errors and warnings<br/>with file and line references"]
    G --> H
    H --> R["Reviewer investigates findings<br/>and assesses scenario outcome"]
```

### Automated Results and Log Checks

The CI evidence checker discovers the latest run for each checked-in scenario in the top-level results and comparison evidence directories. It checks that required results and logs exist and are non-empty, validates the `result.json` schema, and checks agreement between the scenario, run ID, stack, and configuration wherever those values are recorded. If `readiness.json` is present, inspect it for inconsistencies; its absence is allowed.

Scan logs for known launch failures, crashes, missing dependencies, and indications that a run did not complete despite a reported pass. Use rules appropriate to the selected stack and scenario: a fault-injection test may intentionally produce diagnostic errors, so an `ERROR` line alone must not fail the check. The verifier requires a passing verdict and non-empty AWSIM and Autoware logs for each latest run.

Report definite structural failures, such as malformed results or missing required files, as CI errors. Report potentially unexpected log output or outcome inconsistencies as findings for reviewer investigation, with file and line references. Keep the evidence-check result distinct from the scenario's recorded verdict.

### Reviewer Evidence Check

The developer is responsible for running the submitted code and reporting its outcome honestly. Reviewers use the summary block to locate the committed run directory, identify the stack and configuration, inspect `result.json` and the scenario, and read the simulator and selected stack's logs. Missing logs or limitations should be explained in the summary. A change to simulation files requires new passing launch-mode evidence for every checked-in scenario.

CI reports code quality results and automated evidence findings; the reviewer assesses the simulation outcome, investigates flagged issues, and reviews the supporting logs. Committed logs and results are self-reported evidence and do not certify that a simulation ran.

---

## 7. Implementation Deliverables

1. **Environment profiles:** Pinned runtime dependencies and launch settings for each supported stack. The initial Autoware/AWSIM profile uses the existing `driveguard-env` container; additional stacks provide their own supported environment.
2. **Runner output:** Write the scenario copy, result, and process logs to `results/<UTC timestamp>_<scenario>/` with the naming convention in section 3.
3. **`scripts/check_readiness.py`:** Readiness checker using the selected adapter's capabilities and interface checks, writing `readiness.json` when available.
4. **PR description template:** Include the run directory, scenario, stack, stack configuration, verdict, mode, and notes from section 3.
5. **`.github/workflows/pr-quality.yml`:** GitHub Actions workflow executing code linters, unit tests, and submitted-evidence checks.
6. **`scripts/ci/verify_pr_evidence.py`:** Proposed checker for required files, result schema, cross-file consistency, and scenario-aware simulator/stack log rules, producing actionable errors and warnings.
7. **Self-hosted GPU scenario suite (planned):** A workflow on a team GPU machine that runs a small scenario suite in the `driveguard-env` container, records which `driveguard-env` version it used, and runs `scripts/install.sh verify` from `driveguard-env` first. It runs one job at a time, since AWSIM and Autoware use about 6.8 GB of GPU memory.
