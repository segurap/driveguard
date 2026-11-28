# DriveGuard

**DriveGuard** is an automated test bench for autonomous driving stacks operating with the [AWSIM](https://github.com/autowarefoundation/AWSIM) simulator. It coordinates scenario execution, injects scheduled sensor faults, and independently monitors and scores vehicle safety behavior.

- Run scenarios with the [scenario runner](driveguard_scenario_runner/README.md).
- Prepare reports and verify evidence with [DriveGuard configuration comparison](driveguard_config_compare/README.md).
- Follow the [GPU comparison runbook](docs/driveguard_config_compare/gpu-runbook.md) and [recording guide](docs/driveguard_config_compare/recording-guide.md) for manual and wrapper workflows.
- Review the [recorded comparison results](results/driveguard_config_compare/README.md).
- Build and run the Autoware + AWSIM container from [driveguard-env](https://github.com/segurap/driveguard-env).

For design and architecture specifications, refer to:
* **[Architecture & Interface Design](docs/architecture-and-interfaces.md)**
* **[Fault Injection Design](docs/fault-injection-design.md)**
* **[Headless Execution & Quality Gates](docs/DriveGuard_GPU_CI_Headless_Execution_Design.md)**

---

## Quickstart

### Build the scenario runner

Copy the DriveGuard checkout into the prepared `driveguard-env` container at
`~/driveguard_ws/src/driveguard`. After the copy, open a shell **inside the
container** and run the commands below from **`~/driveguard_ws`**, the colcon
workspace root. The checkout stays in `src/driveguard`.

```bash
cd "$HOME/driveguard_ws"
source /opt/ros/humble/setup.bash
source "$HOME/autoware/install/setup.bash"
colcon build --packages-select driveguard_scenario_runner
source install/setup.bash
```

Rebuild after changing the scenario runner package if you run it directly.
For GPU PR evidence, `./ci/run_autoware.sh --all` builds the current checkout
in a fresh workspace automatically. See the [scenario runner build and run
instructions](driveguard_scenario_runner/README.md#build) for the container
layout and launch options.

## Local Development (Non-GPU Mode)

All code quality checks and unit tests run locally without requiring a GPU, AWSIM, or Autoware.

### 1. Set up the local Python environment

The setup script creates `.venv` and installs development dependencies. On a ROS
2 Humble host such as the RunPod container, run `bash ci/setup_env.sh` so the venv
uses Humble's system Python and can import installed system packages such as
NumPy. On other hosts, the script uses `uv` when available and falls back to
`python3 -m venv` and pip.

```bash
# Automated setup (restores CI script permissions, then creates .venv):
bash ci/setup_env.sh

# Or manually on a non-ROS host:
uv venv && source .venv/bin/activate && uv pip install -r requirements-dev.txt
```
*(Standard fallback: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt`)*

The `ci/` runners automatically detect and use `.venv`.
Setup installs development tools without inheriting the ROS overlay's Python
package path. During tests, the runners source ROS for the message imports and
disable automatic loading of unrelated pytest plugins.

#### RunPod fault patches

The `driveguard-env` directory is a **sibling of `driveguard_ws`** in the
container's home directory. The fault patch files are maintained in
[driveguard-env](https://github.com/segurap/driveguard-env).

```text
/home/dev/
├── driveguard-env/                  # Environment files and build-time patches
│   └── patches/launcher/autoware_launch/
│       ├── 0002-driveguard-lidar-input.patch
│       └── 0003-driveguard-gnss-input.patch
├── autoware/                       # Autoware source and installed packages
└── driveguard_ws/
    └── src/
        └── driveguard/              # DriveGuard checkout and CI setup
```

If transferring the patch files themselves, copy them to
`$HOME/driveguard-env/patches/launcher/autoware_launch/` inside the container.
For an already built RunPod image, you can repair the installed remaps using
only the updated DriveGuard checkout. Copying patch files into the environment
directory records the patch files there. Applying them to a built workspace
also requires updating its launch source and rebuilding the affected packages.

With AWSIM and Autoware stopped, run:

```bash
cd "$HOME/driveguard_ws/src/driveguard"
bash ci/setup_env.sh
python3 -m integration.setup_autoware_faults --check
```

For another built Autoware workspace, set `DRIVEGUARD_AUTOWARE_WS` for setup and
pass its path to `--workspace` for the check.

### 2. Running Local Quality Checks
Run local quality gates before committing:

```bash
./ci/run_ci.sh
```

Use `./ci/run_ci.sh --all` on a ROS 2 host to run the ROS and non-ROS Python
tests. It needs the Autoware message packages and FFmpeg (including `ffprobe`).
When PowerShell is available, it also runs the Windows recording wrapper test.
Hosted PR CI requires that test. The camera timing test also needs `DRIVEGUARD_ENV_DIR` set to a checkout of
`driveguard-env` with frame timing support.

### 3. One-Line Fake Stack Test Execution
Run the complete Fake Autoware suite from the repository root. Its pytest cases use inline scenarios and temporary output directories. PR evidence in `results/` comes from the GPU suite below.

```bash
./ci/run_fake.sh
```

*Note: If running on a host without ROS 2 (e.g. macOS), this command automatically invokes Docker with `public.ecr.aws/n7n3k6p6/driveguard-env:vnc-latest` to run the scenarios in a containerized environment.*

---

## Check-In & PR Workflow

All PRs must pass automated quality gates in GitHub Actions:
* **Fast PR Quality Gates** ([`.github/workflows/pr-quality.yml`](.github/workflows/pr-quality.yml)): Runs linting, the build metadata check, non-ROS tests including recording and comparison tests, and evidence verification.
* **ROS 2 Fake Stack Tests** ([`.github/workflows/fake-stack.yml`](.github/workflows/fake-stack.yml)): Runs end-to-end Fake Autoware scenarios in a ROS 2 Humble core container with pinned Autoware message packages.

### Automated Evidence Generation (Autoware Mode)
CI requires the newest recorded run for each scenario to pass. It checks
`results/` and the committed configuration-comparison run archive. A PR that
changes the runner, scenarios, launch script, package configuration, or stack
integration must add fresh launch-mode evidence for every scenario. The
recorded run start date must be on or after the PR opening date, using UTC
for both dates. Each run must record the DriveGuard and Autoware revisions and
include non-empty AWSIM and Autoware logs.

Run the suite from a committed checkout on a GPU host with AWSIM, Autoware,
and the full test dependencies installed. Launch mode checks for an NVIDIA GPU,
a working X display (`$DISPLAY` or `:0`), and a free simulator before starting.
The CI runner and recorder share a per-user lock.

```bash
# Run the full automated suite, then the baseline and every fault scenario.
./ci/run_autoware.sh --all

# Select an individual scenario after the same automated tests.
./ci/run_autoware.sh --scenario driveguard_scenario_runner/scenarios/shinjuku_gnss_loss.yaml
```

The GPU runner builds the current checkout in an isolated workspace, stops at
the first failure, and saves the generated evidence under `results/`. Open a
run's `ci-status.json` for the runner exit code and evidence-check status. For an
off-machine run, copy each complete run directory back into your checkout's
`results/`. Run `./ci/verify_evidence.sh --latest`, then commit the new run
directories and use the runner's evidence summary in the PR. The **Shinjuku baseline drive** uses
`shinjuku_spawn_to_lanelet136` as its scenario ID because the route ends on
map lanelet 136 after passing two traffic lights.

### Run GNSS delay and export its report

From a prepared Autoware B GPU checkout with dependencies and sensor remaps
installed, run:

```bash
DRIVEGUARD_AUTOWARE_SETUP="$HOME/autoware-b/install/setup.bash" \
  bash ci/run_autoware.sh --export-report \
  --scenario driveguard_scenario_runner/scenarios/shinjuku_gnss_delay.yaml \
  --stack-config autoware-b --pins "$HOME/driveguard-env/pins.env"
```

After the scenario passes and its evidence is validated, open the printed
`run-report.md` path. The report is saved beside `result.json` in the run
directory. If export fails, the command returns an error and leaves the run
evidence available.

For a selected diagnostic run, opt in to a 5 fps ROS camera MP4:

```bash
./ci/run_autoware.sh \
  --scenario driveguard_scenario_runner/scenarios/shinjuku_lidar_dropout.yaml \
  --record-camera /workspace/driveguard-recordings
```

The GPU host needs the ROS camera recorder and its ROS/OpenCV dependencies.
Set `DRIVEGUARD_CAMERA_RECORDER` if the script is outside
`$HOME/driveguard-env/scripts/record_ros_camera.py`. Keep media in a separate
directory from the PR evidence. The recorder retains its status and logs there
along with the MP4. For window video, ROS bags, or checksummed downloads, see the
[recording guide](docs/driveguard_config_compare/recording-guide.md).

### Nightly Autoware Baseline

The [nightly workflow](.github/workflows/nightly-baseline.yml) runs at
08:23 UTC and supports manual runs. It creates a fault matrix from the newest
committed run for each recorded scenario and Autoware variant, including
comparison evidence nested under `results/`. Missing cells and failing
outcomes remain visible. The report shows the recorded time and source revision
for retained evidence.

The Actions summary shows the simulation run matrix, full scorecards for the
latest passing variant runs, execution history, and the linked evidence guides.
It also reports Python coverage for the combined and Fake Autoware suites.
Best results use passing runs under matching scenario settings, with audited
pre-fault motion required for stop-time records. See the
[nightly metric definitions](results/driveguard_config_compare/nightly-metrics.md)
for timing, fallback, and repeatability rules. Download the
`nightly-autoware-baseline` artifact for full run IDs, metrics, diagnostics,
fault timing, seeds, evidence paths, Python coverage, and A/B scorecards.

---

## Full GPU Simulation (Reference)

To run end-to-end simulations with AWSIM and the full autonomy stack, refer directly to the source documentation:

* **Host & Container Setup**: Refer to **[driveguard-env](https://github.com/segurap/driveguard-env)** ([README](https://github.com/segurap/driveguard-env/blob/main/README.md) and [`docs/headless-run.md`](https://github.com/segurap/driveguard-env/blob/main/docs/headless-run.md)) for host prerequisites, GPU passthrough, and starting the `driveguard-dev` container.
* **Scenario Execution & Configuration**: Refer to **[driveguard_scenario_runner/README.md](driveguard_scenario_runner/README.md)** for execution modes (`--rviz`, `--attach`), YAML scenario syntax, timeout settings, and sensor fault parameters.

---

## Repository Layout

```text
driveguard/
├── .github/
│   ├── workflows/
│   │   ├── pr-quality.yml       # Fast PR quality gates (<15s, no container)
│   │   └── fake-stack.yml       # Containerized ROS 2 Fake Autoware scenarios
│   └── pull_request_template.md # Template for PR descriptions & evidence blocks
├── ci/
│   ├── run_ci.sh                # Top-level CI master orchestrator
│   ├── run_autoware.sh          # One-line Autoware runner (stops on first failure)
│   ├── run_fake.sh              # One-line Fake-Stack runner (stops on first failure)
│   ├── setup_env.sh             # Local virtualenv setup using uv
│   ├── lint.sh                  # Language-aware linting & static analysis
│   ├── build.sh                 # Non-GPU colcon / package build runner
│   ├── test.sh                  # Unit and FakeAutoware test runner
│   ├── verify_evidence.sh       # Evidence check shell wrapper
│   └── verify_pr_evidence.py    # Python artifact, schema, & log crash scanner
├── docs/                        # Architecture, fault injection & CI designs
├── driveguard_config_compare/   # Configuration comparison and recording tools
├── driveguard_scenario_runner/  # Scenario runner package (see subfolder README)
├── integration/                 # Stack integration scripts and launch patches
├── results/                     # Committed simulation run evidence directories
├── pyproject.toml               # Python project configuration
└── requirements-dev.txt         # Minimal Python packages for local development
```
