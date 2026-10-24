# DriveGuard — Simplified GPU Execution, Quality Gates & PR Verification Design

**Project:** DriveGuard Robotics<br>
**Document type:** Simplified Implementation Design<br>
**Status:** Approved for Implementation<br>

---

## 1. Purpose & The 4 Desired Outcomes

This design establishes an efficient, reproducible test and continuous-integration workflow for Autoware and DriveGuard to achieve the **4 Desired Outcomes**:

1. **GPU Runner Baseline:** Standardized, containerized DriveGuard/Autoware/AWSIM test execution running identically on either a **Runpod NVIDIA GPU instance** or a **supported local NVIDIA GPU host**.
2. **Language-Aware Quality Checks:** Fast, automated unit, lint, format, and static-analysis checks in CI for all languages in the repo (Python, C++, ROS 2 packages, YAML).
3. **Environment Readiness:** Preflight validation that verifies host, GPU, container, and ROS 2 interfaces *before* starting simulation, outputting a machine-readable `readiness.json`.
4. **Headless Execution & Evidence:** Automated, non-interactive execution of AWSIM + Autoware scenarios producing verifiable outcome artifacts (`manifest.json`, `result.json`, execution logs).

### Key Architectural Constraint: User-Submitted GPU Evidence

> [!IMPORTANT]
> **GitHub Actions cannot run GPU-enabled simulation tests** due to runner hardware and cost constraints.<br>
> GPU-enabled tests against AWSIM and Autoware **must be run by the developer** (locally or on Runpod) against the exact Git commit hash of the PR. The resulting evidence bundle is submitted with the PR, and a **CI Log Checker** validates the evidence before merging.

---

## 2. End-to-End Workflow Architecture

```mermaid
flowchart TD
    subgraph Developer [Developer Environment: Local or Runpod GPU]
        A[Commit Code Changes] --> B[Run Headless Simulation Script]
        B -->|Injects git rev-parse HEAD| C[Execute Preflight Checks]
        C -->|READY| D[Launch Headless AWSIM + Autoware]
        D --> E[DriveGuard Scenario Execution & Scoring]
        E --> F[Generate Evidence Bundle in test_results/]
        F --> G[git add test_results/ & git commit / push PR]
    end

    subgraph CI [GitHub Actions CI: Standard CPU Runner]
        G --> H[Trigger PR CI]
        H --> I[Fast CPU Quality Lane: Lint, Format, Unit Tests]
        H --> J[PR Evidence & Log Checker]
        J --> K{Verify Submitted Evidence}
        K -->|Commit SHA matches PR HEAD & Verdict == PASSED| L[PASS: Merge Allowed]
        K -->|Missing logs / SHA mismatch / Verdict != PASSED| M[FAIL: Reject PR]
        I --> N{Quality Checks Pass?}
        N -->|Yes| L
        N -->|No| M
    end
```

---

## 3. Developer GPU Execution & Commit-Hash Binding (Outcome 1 & 4)

Developers execute simulation tests using a single reproducible script backed by a pinned OCI container (Ubuntu + ROS 2 Humble + CUDA/TensorRT + AWSIM + Autoware):

```bash
./scripts/run_simulation.sh --scenario scenarios/smoke.yaml --headless
```

### Automatic Commit Hash Binding

The script extracts the current commit hash (`git rev-parse HEAD`) and records it directly into the run metadata. This guarantees the simulation ran against the exact code submitted in the PR.

### Submitted Evidence Directory Structure

The test run outputs a lightweight, version-controlled evidence bundle under `test_results/<commit_sha>/`:

```text
test_results/<commit_sha>/
├── manifest.json       # Commit SHA, timestamp, host profile, scenario ID, checksums
├── readiness.json      # Preflight check results (L0–L3) and status (READY / NOT_READY)
├── result.json         # Scenario verdict (PASSED/FAILED), criteria, and metrics
├── execution.log       # Consolidated, sanitized execution & lifecycle log
└── ros_topics.log      # Verification of active ROS 2 sensor/clock topics
```

*(Heavy artifacts like raw rosbag recordings or video captures remain stored on the local host or remote Runpod volume; only the verification logs and JSON metadata are committed to Git).*

---

## 4. Environment Readiness Preflight (Outcome 3)

Readiness checks execute before AWSIM or Autoware start to avoid wasting compute and prevent infrastructure failures from being misclassified as scenario failures:

| Level | Scope | Checks |
|---|---|---|
| **L0 — Host & GPU** | Hardware | NVIDIA driver loaded, CUDA accessible via `nvidia-smi`, container GPU passthrough active |
| **L1 — Workspace** | Dependencies | ROS 2 Humble sourced, Autoware overlay built, scenario YAML & map assets present |
| **L2 — ROS Graph** | Interfaces | `/clock` publishing, vehicle state and control topics available |

If any check fails, the runner emits `readiness.json` with status `NOT_READY` and aborts immediately.

---

## 5. Headless Simulation & Outcome Classification (Outcome 4)

- **Headless Launch:** AWSIM runs in offscreen/virtual display mode (e.g., Unity `-batchmode` with offscreen rendering or virtual framebuffer) alongside Autoware nodes.
- **DriveGuard Scenario Runner:** Engages vehicle, monitors route progress, and injects configured faults.
- **Watchdog:** Enforces timeouts and safety limits without masking Autoware responses.
- **Verdicts:**
  - `PASSED`: All criteria met, evidence complete.
  - `FAILED`: Autoware safety criterion violated (e.g., collision, out-of-bounds, MRM failure).
  - `INVALID`: Missing telemetry, dropped topics, or infrastructure disruption during run.
  - `NOT_READY`: Preflight checks failed prior to simulation.

---

## 6. GitHub Actions Quality Gates & Commit Checker (Outcome 2)

All CI steps run on standard, low-cost GitHub-hosted CPU runners on every pull request.

```mermaid
flowchart LR
    A[PR Push] --> B[Job 1: Code Quality]
    A --> C[Job 2: PR Evidence Checker]
    B --> D[Lint: Ruff, clang-format, yamllint]
    B --> E[Unit Tests: pytest, colcon test]
    C --> F[Validate test_results/<PR_HEAD_SHA>/]
    F --> G[Check: manifest.commit_sha == PR_HEAD_SHA]
    F --> H[Check: readiness.status == READY]
    F --> I[Check: result.verdict == PASSED]
    F --> J[Check: Required logs present & non-empty]
```

### The PR Evidence Checker (`scripts/ci/verify_pr_evidence.py`)

The checker executes in GitHub Actions and strictly enforces:

1. **Existence:** Evidence folder `test_results/<HEAD_SHA>/` must exist in the PR commit.
2. **Commit SHA Match:** `manifest.json`'s `commit_sha` must equal `github.event.pull_request.head.sha` (or `GITHUB_SHA`). If a developer submits stale logs from an earlier commit, the PR is rejected.
3. **Readiness:** `readiness.json` must report `"status": "READY"`.
4. **Verdict:** `result.json` must report `"verdict": "PASSED"`.
5. **Log Integrity:** `execution.log` and `ros_topics.log` must be present, non-empty, and free from fatal launch errors.

If any check fails, the CI status check fails, blocking the PR from merging.

---

## 7. Implementation Deliverables

1. **`docker/`:** Standardized Dockerfile for Ubuntu + ROS 2 Humble + Autoware + AWSIM.
2. **`scripts/run_simulation.sh`:** Single-command execution script that binds the commit hash, runs preflight, executes the scenario headlessly, and writes `test_results/<commit_sha>/`.
3. **`scripts/check_readiness.py`:** Preflight checker writing `readiness.json`.
4. **`scripts/ci/verify_pr_evidence.py`:** CI validation script that inspects submitted test artifacts against the PR commit hash.
5. **`.github/workflows/pr-quality.yml`:** GitHub Actions workflow executing code linters, unit tests, and `verify_pr_evidence.py`.
