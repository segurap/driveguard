# DriveGuard configuration comparison

On Windows, enable Git long-path support in this checkout because evidence paths
include the build identity and original run ID.

```powershell
git config core.longpaths true
```

For a new checkout, pass `--config core.longpaths=true` to `git clone`.

Run `driveguard_config_compare/prepare_comparison.py` from the local `driveguard` repository. It
uses the existing `driveguard_scenario_runner.compare` implementation, so the
scorecard and equivalence checks are the same as `compare_runs`. No Pod, ROS
installation, or simulation launch is needed. Use Python 3.10+ with PyYAML.

The selected **A** configuration is the team's pinned reference snapshot
`c200559...`, with Core **1.9.0**, Universe **0.52.1**, Launch **0.52.0**.
**B** is Autoware **1.8.0** at `5b27e88...`, with Core **1.8.0**, Universe
**0.51.0**, Launch **0.51.0**. A's component versions do not assign an overall
release label to its untagged top-level snapshot. Full identities and source
verification context are in the [GPU runbook](../docs/driveguard_config_compare/gpu-runbook.md)
and generated scorecards.

For the optional offline bag-velocity review, also install `zstandard`. Both
dependencies are listed in `driveguard_config_compare/requirements.txt`:

```powershell
python -m pip install -r .\driveguard_config_compare\requirements.txt
```

The script verifies each archive against the adjacent `download-manifest.json`,
then copies selected evidence into the repository. It rejects unsafe archive
paths, links, duplicate files, checksum mismatches, incomplete recordings,
invalid runs, wrong stack profiles, and blocked comparisons. Recording helper snapshots stay in the verified source archives. Their member names
and SHA-256 hashes are retained in provenance.

## Baseline command

From Windows PowerShell at the `driveguard` repository root:

```powershell
python -B .\driveguard_config_compare\prepare_comparison.py `
  --a-archive "$HOME/OneDrive/Documents/DriveGuard-backups/recorded-a-full-003/clips-pre5-post5-crf26/recording-bundle.tar.gz" `
  --b-archive "$HOME/OneDrive/Documents/DriveGuard-backups/recorded-b-full-001/clips-pre5-post5-crf26/recording-bundle.tar.gz" `
  --case baseline `
  --output-dir .\results\driveguard_config_compare\baseline
```

From the parent `Drivegaurd_v1.0` directory, prefix script/output paths with
`driveguard/`. Keep the download manifests beside their respective archives.
Original archives remain unchanged. An existing output directory is refused;
use a new output name for another preparation rather than overwriting evidence.

## Output and review

```text
results/driveguard_config_compare/
  baseline/                         # comparison.json/md, review.json/md, provenance.json
  lidar-dropout/                    # same reports plus velocity-audits/<build>/
  run-evidence/
    autoware-snapshot-c200559/
      baseline/<original-run-id>/
        result.json
        scenario.yaml
        logs/awsim.log
        logs/autoware.log
        recording-metadata/         # requests, status, events, logs, bag/clip metadata
      lidar-dropout/<original-run-id>/
    autoware-1.8.0/
      baseline/<original-run-id>/
      lidar-dropout/<original-run-id>/
  historical/baseline-before-lidar-patch/
```

Run files are copied byte-for-byte. Reports contain relative run paths so they
remain usable in a teammate's checkout. Movies, camera timing sequences, and ROS
bag data remain outside Git; bag metadata and clipping manifests are retained.
Source archive hashes identify the external media and helper snapshots. Shared
run evidence is stored once, keyed by build, scenario and original run ID.
Concurrent preparations and retries reuse it only after checking every file
and hash. A failed preparation can leave a complete shared run for a later retry. File extraction is
limited to 50 MiB per file and 200 MiB per side to catch unexpectedly large logs.

Review `comparison.md` together with `review.md`. Engine equivalence checks cover
scenario contents, launch/attach mode, simulator/map pins, fault settings, and
distinct stack identities. Supplementary review records differences the engine
does not block, including patch inventories and recorder settings. Technical
comparability is not proof of identical operating conditions or a statistically
significant stack ranking. Traffic is unseeded, startup depends on engine/cache
state, and MRM state-transition totals include startup/recovery activity.

Inspect the original result diagnostics and logs before interpreting outcomes.
Review extracted evidence for secrets and log findings before staging a commit.
This command does not stage, commit, push, or open PRs.

## Add the LiDAR comparison later

The completed fault-pair command is:

```powershell
python -B .\driveguard_config_compare\prepare_comparison.py `
  --a-archive "$HOME/OneDrive/Documents/DriveGuard-backups/recorded-a-lidar-001/clips-pre5-post5-crf26/recording-bundle.tar.gz" `
  --b-archive "$HOME/OneDrive/Documents/DriveGuard-backups/recorded-b-lidar-001/clips-pre5-post5-crf26/recording-bundle.tar.gz" `
  --case lidar `
  --output-dir .\results\driveguard_config_compare\lidar-dropout
```

Use a new output name to reproduce either comparison locally if the indicated
directory already exists. The earlier baseline using `recorded-a-full-002`
remains in `historical/baseline-before-lidar-patch` as historical evidence.

LiDAR preparation requires dropout results with `fault_score`. The review adds
reported suppression counts, scan-stamp interval checks, the relay end log,
and stopping-threshold observations. A near-zero stop time/distance is flagged:
it may describe a vehicle already stopped or moving very slowly, rather than
braking in response to the fault. The configured stopping threshold remains
provisional. Raw/relayed LiDAR is not in the default eight-topic bags; total
forwarding counters do not measure a post-fault rate.

## Refresh supplemental review notes

After review logic changes, verify retained file hashes and regenerate only
`review.json`/`review.md` without touching raw evidence or the engine scorecard:

```powershell
python -B .\driveguard_config_compare\prepare_comparison.py `
  --refresh-review --output-dir .\results\driveguard_config_compare\lidar-dropout
```

Operator-supplied context about manual runtime patching is recorded separately
in `results/driveguard_config_compare/operator-notes.md`. It does not rewrite the patch
inventory in the original result files.

## Audit pre-fault velocity without a Pod

The repository's `driveguard_config_compare/audit_fault_velocity.py` verifies the selected archive
against comparison provenance, decompresses the finalized bag into a disposable
local SQLite copy, and reads it with `mode=ro&immutable=1`. It accepts the
documented CDR1 VelocityReport layout, verifies the decoded count against bag
metadata, and uses each message's Header simulation timestamp. It never opens a
live recorder database or runs archived scripts.

```powershell
python -B .\driveguard_config_compare\audit_fault_velocity.py `
  --comparison-dir .\results\driveguard_config_compare\lidar-dropout `
  --side autoware-snapshot-c200559 `
  --archive "$HOME/OneDrive/Documents/DriveGuard-backups/recorded-a-lidar-001/clips-pre5-post5-crf26/recording-bundle.tar.gz" `
  --output-dir .\results\driveguard_config_compare\lidar-dropout\velocity-audits\autoware-snapshot-c200559
```

Repeat with `--side autoware-1.8.0`, its archive, and
`velocity-audits/autoware-1.8.0`. Existing audit output
is refused; use a new directory to reproduce it. Each audit produces:

- `summary.json`: source hashes, message counts, speed and sampling checks.
- `samples.csv`: every velocity sample within five seconds of fault onset.
- `review.md`: findings and decoding/source limitations.

Fault onset is the first actual dropped-scan stamp from `fault_score`, rather
than the planned time or wall-clock log. Speed is `abs(longitudinal_velocity)`,
matching the runner. An already-stopped classification requires fresh samples,
at least 0.8 seconds of coverage in the preceding second, no gap over 0.25
seconds, and every sample at/below the configured threshold. Clock reset or
unknown message layouts are refused. This is a bag-message review, not an
independent ground-truth or causal safety assessment.

After audits are present, `--refresh-review` includes their conclusions when
their run IDs and archive hashes match the selected comparison. To refresh only
Markdown scorecard formatting while preserving `comparison.json` and its data:

```powershell
python -B .\driveguard_config_compare\prepare_comparison.py `
  --refresh-scorecard --output-dir .\results\driveguard_config_compare\lidar-dropout
```

The A audit found 30 zero-speed samples in the second before fault onset; B's
last pre-fault sample was about 4.09 m/s. Consequently the 0.02-versus-3.55-second
stop scores are not a like-for-like braking response comparison. Original
verdicts and measured scores remain unchanged.

Decoder/classification tests:

```powershell
python -B -m unittest discover -s driveguard_config_compare/tests -p test_audit_fault_velocity.py -v
```

## Tests

```powershell
python -B -m unittest discover -s driveguard_config_compare/tests -p test_prepare_comparison.py -v
```

Tests build small fixture archives and check safe selection, byte preservation,
portable paths, checksum failures, invalid runs, scenario mismatches, and refusal
to overwrite prior evidence. They do not start a Pod or execute archive code.

## Recording and execution

Use the [GPU runbook](../docs/driveguard_config_compare/gpu-runbook.md) to prepare
and launch scenarios, and the [recording guide](../docs/driveguard_config_compare/recording-guide.md)
for manual Linux and Windows wrapper workflows. Recording helpers are in
`driveguard_config_compare/recording/`; the scenario runner owns stack launch,
fault injection and scoring.

The report engine continues to be provided by `driveguard_scenario_runner.compare`
and the `compare_runs` entry point. Existing `autoware-a` and `autoware-b` launch
profiles and JSON side keys map to the descriptive build directories above.

## Migrate earlier comparison evidence

The migration command verifies all retained source hashes, copies evidence into
the shared layout and regenerates report links. Run it with a fresh destination.

```powershell
python -B .\driveguard_config_compare\prepare_comparison.py `
  --migrate-legacy-root .\results\config-comparison `
  --output-dir .\results\driveguard_config_compare
```

Migration preserves run IDs, source bytes, archive hashes, measured values and
verdicts. Comparison JSON run paths are rewritten for the new locations. Source
helper snapshots remain available in the original archives and the preceding Git
checkpoint. Verify the migrated tree before removing the old directory.
Legacy self-contained comparisons remain readable by the review and audit tools.

## Verify committed comparisons

From the repository root, verify the retained evidence and recomputed scores.

```powershell
python -B .\driveguard_config_compare\prepare_comparison.py `
  --verify --output-dir .\results\driveguard_config_compare\baseline
python -B .\driveguard_config_compare\prepare_comparison.py `
  --verify --output-dir .\results\driveguard_config_compare\lidar-dropout
```

## Tool layout

```text
driveguard_config_compare/
  prepare_comparison.py
  audit_fault_velocity.py
  requirements.txt
  recording/
    Invoke-RecordedPodRun.ps1
    recorded_run.py
    clip_recording.py
  tests/
```
