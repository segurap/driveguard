# DriveGuard

**DriveGuard** is an automated test bench for autonomous driving stacks operating with the [AWSIM](https://github.com/autowarefoundation/AWSIM) simulator. It coordinates scenario execution, injects scheduled sensor faults, and independently monitors and scores vehicle safety behavior.

- Run scenarios with the [scenario runner](driveguard_scenario_runner/README.md).
- Prepare reports and verify evidence with [DriveGuard configuration comparison](driveguard_config_compare/README.md).
- Follow the [GPU comparison runbook](docs/driveguard_config_compare/gpu-runbook.md) and [recording guide](docs/driveguard_config_compare/recording-guide.md) for manual and wrapper workflows.
- Review the [recorded comparison results](results/driveguard_config_compare/README.md).

For design and architecture specifications, refer to:
* **[Architecture & Interface Design](docs/architecture-and-interfaces.md)**
* **[Fault Injection Design](docs/fault-injection-design.md)**
* **[Headless Execution & Quality Gates](docs/DriveGuard_GPU_CI_Headless_Execution_Design.md)**

---

## Local Development (Non-GPU Mode)

All code quality checks and unit tests run locally without requiring a GPU, AWSIM, or Autoware.

### 1. Setup Local Environment with `uv`
We use **[`uv`](https://github.com/astral-sh/uv)** to keep all dependencies local in `.venv`:

```bash
# Automated setup (creates .venv and installs dependencies):
./ci/setup_env.sh

# Or manually:
uv venv && source .venv/bin/activate && uv pip install -r requirements-dev.txt
```
*(Standard fallback: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt`)*

The `ci/` runners automatically detect and use `.venv`.

### 2. Running Local Quality Checks
Run all quality gates before committing:

```bash
./ci/run_ci.sh
```

### 3. One-Line Fake Stack Test Execution
Run the complete fake-stack test suite in a single command (halts at the first failure):

```bash
./ci/run_fake.sh
```
*Note: If running on a host without ROS 2 (e.g. macOS), this command automatically invokes Docker with `public.ecr.aws/n7n3k6p6/driveguard-env:vnc-latest` to run the scenarios in a containerized environment.*

---

## Check-In & PR Workflow

All PRs must pass automated quality gates in GitHub Actions:
* **Fast PR Quality Gates** ([`.github/workflows/pr-quality.yml`](.github/workflows/pr-quality.yml)): Runs in ~10 seconds on a standard runner (linting, build metadata check, unit tests, and evidence verification).
* **ROS 2 Fake Stack Tests** ([`.github/workflows/fake-stack.yml`](.github/workflows/fake-stack.yml)): Runs end-to-end Fake Autoware scenarios in a ROS 2 Humble core container with pinned Autoware message packages.

### Automated Evidence Generation (Autoware Mode)
Because GitHub Actions runners have no GPUs, PRs affecting driving, routing, or fault logic must include simulation evidence executed by the developer on a local or Cloud GPU.

To run scenarios, validate results, and stop at the first failure:

```bash
# Run baseline scenario (stops immediately if it fails):
./ci/run_autoware.sh

# Or run all baseline & fault scenarios in sequence (halts on first error):
./ci/run_autoware.sh --all

# Or run a specific scenario:
./ci/run_autoware.sh --scenario driveguard_scenario_runner/scenarios/shinjuku_gnss_loss.yaml
```

**What this automates:**
1. Executes scenario(s) via `driveguard_scenario_runner/run.sh`.
2. **Stops immediately at the first failure** (non-zero exit code or non-pass verdict) to avoid wasting GPU compute time.
3. Automatically validates the generated run directory in `results/` using `verify_pr_evidence.py`.
4. Prints the formatted Markdown summary block ready to copy and paste into your PR description!

---

## Full GPU Simulation (Reference)

To run end-to-end simulations with AWSIM and the full autonomy stack, refer directly to the source documentation:

* **Host & Container Setup**: Refer to **[`../driveguard-env`](../driveguard-env)** ([`../driveguard-env/README.md`](../driveguard-env/README.md) and [`../driveguard-env/docs/headless-run.md`](../driveguard-env/docs/headless-run.md)) for host prerequisites, GPU passthrough, and starting the `driveguard-dev` container.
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
