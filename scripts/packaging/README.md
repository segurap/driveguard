# Task 4.6 packaging handoff

From a checkout containing this directory and candidate commit `d6e936e978ba8ddbcc096d6ec7b70a262765b011`, run the wrapper in Linux or Ubuntu WSL with Python 3, Git, ROS 2 Humble, and `colcon`:

```bash
# Export the pinned source, build it, and verify the saved baseline comparison.
python3 scripts/packaging/reproduce_packaging.py
```

The wrapper exports the commit into a fresh temporary workspace. It verifies the installed CLI, four scenarios and their criteria files, and both Autoware profiles. The installed comparator writes `scorecard/comparison.md` and `scorecard/comparison.json`. It checks the run IDs, verdicts, comparability, and metric rows against the [recorded baseline scorecard](../../results/driveguard_config_compare/baseline/comparison.md). The wrapper prints the workspace path, which also contains the build log and installed-file inventory.

The inputs are in [packaging-config.json](packaging-config.json). The configured `source_sha256` verifies the sorted file paths, executable flags, and file contents. Git tar headers and directory metadata can vary across hosts, so the wrapper verifies the exported source independently of those details. Use `--config` to select a different package or comparable pair.

## Run without a Git checkout

From the repository root, export the exact candidate. The Git options match the wrapper and ensure the same file bytes on Windows and Linux:

```bash
git -c core.autocrlf=false -c core.eol=lf archive --format=tar -o candidate.tar d6e936e978ba8ddbcc096d6ec7b70a262765b011
```

Copy `candidate.tar`, `reproduce_packaging.py`, `build-candidate.sh`, and `packaging-config.json` into one directory on the target host. Run this inside that directory:

```bash
python3 reproduce_packaging.py ./candidate.tar
```

The archive-based workflow verifies the same pinned source and exports the same reports without requiring repository history on the target.

## Optional live GPU smoke run

Run on a prepared NVIDIA GPU host using the [pinned Autoware B image](../../docs/driveguard_config_compare/gpu-runbook.md). Use a writable temporary directory, ensure the display works, and make sure existing AWSIM and Autoware processes have been shut down. Run the same wrapper with `--smoke`. If the pod has no checkout, copy this directory and the verified candidate archive to it and run `python3 reproduce_packaging.py --smoke ./candidate.tar`.

The smoke mode verifies the Autoware B commit, builds with its overlay, then launches the installed baseline. It saves the new result, scenario, and logs and checks that the verdict is `pass`, mode is `launch`, and the stack commit matches.

## Verification record

The candidate passed the clean ROS 2 build and installed A/B scorecard export. The installed runner also completed a live AWSIM baseline on Autoware B. Run `20261122-155530_shinjuku_spawn_to_lanelet136` recorded `pass` in launch mode, verified the pinned Autoware commit, traveled 415.66 m, and finished 0.86 m from the goal. [Smoke result](evidence/20261122-155530_shinjuku_spawn_to_lanelet136/result.json) · [Scenario](evidence/20261122-155530_shinjuku_spawn_to_lanelet136/scenario.yaml) · [GPU build log](evidence/20261122-155530_shinjuku_spawn_to_lanelet136/build.log) · [Runner log](evidence/20261122-155530_shinjuku_spawn_to_lanelet136/smoke-run.log)

The smoke workspace was built from a Git archive of the pinned DriveGuard candidate. The archive contains no Git metadata, so the original `result.json` records `versions.driveguard` as `null`. The full smoke evidence archive, including the AWSIM and Autoware process logs, is retained offline with SHA-256 `a354a37957ad7e4f253ee6df3d1015a07342466f9f82dc78055ca7b660d6e11a`. The Python `--smoke` path still needs a live GPU run.
