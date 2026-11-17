# Configuration comparison GPU session (4.3)

The completed session used **two images on separate Runpod Pods**. A used the
team's existing ECR image; B was built on an EC2 CPU builder and published to
GHCR. Each image already contains its compiled Autoware workspace. The runner
is a separate, small package from this repo. No in-Pod B compilation is needed
when using the published standalone B image.

This guide coordinates the workflow. Detailed procedures are in
[Recorded Pod runs](recording-guide.md) and
[Prepare comparison evidence](../../driveguard_config_compare/README.md). Both manual Pod-terminal
and Windows-wrapper recording routes are supported.

## 1. Select the correct image and profile

| Configuration | Workspace | Expected top-level Autoware commit | Image used |
| --- | --- | --- | --- |
| A, `autoware-a` | `/home/dev/autoware` | `c2005594240cc60d7e143f4ddbbb5d266a8ee019` | `public.ecr.aws/n7n3k6p6/driveguard-env:vnc-latest` |
| B, `autoware-b` | `/home/dev/autoware-b` | `5b27e88e84683deb4afaf0aa917f80082a608871` | `ghcr.io/snkthk/driveguard-env:vnc-b-snapshot-20261115T162658Z` |

**Autoware A is the team's pinned reference snapshot:** top-level commit
`c2005594240cc60d7e143f4ddbbb5d266a8ee019`, with declared **Core 1.9.0,
Universe 0.52.1, and Launch 0.52.0**. Its build inputs are `driveguard-env/pins.env`
and `autoware.lock.repos`. Those component release tags match the exact lockfile
commits in an official upstream lookup on 2026-11-16. The top-level commit has
no exact matching tag, so we do not describe the whole A snapshot as
"Autoware 1.9.0" solely because Core is 1.9.0.

**Autoware B is the older Autoware 1.8.0 release configuration:** top-level
commit `5b27e88e84683deb4afaf0aa917f80082a608871`, with **Core 1.8.0,
Universe 0.51.0, and Launch 0.51.0**, selected by `pins-b.env` and
`autoware-b.lock.repos`. Its standalone image provides `/home/dev/autoware` as a
compatibility symlink to B. Core, Universe, and Launch have independent version
numbers; A/B labels do not imply a performance ranking. The source-tag lookup
receipt is retained in `driveguard-env/docs/autoware-1.8.0/verification/source-versions.txt`.

The B OCI index digest verified during documentation review is
`sha256:77fe4317e01b8f3d629a5bd57226afee7d1945270a7928beb3bc899e4cb28405`.
Use `ghcr.io/snkthk/driveguard-env@sha256:77fe4317e01b8f3d629a5bd57226afee7d1945270a7928beb3bc899e4cb28405`
for an immutable B deployment reference. A's source commit was verified in the
runs, but its ECR image digest was not captured. Do not equate a mutable tag
with an immutable deployment identity.

Build/publication instructions belong in the separate `driveguard-env` repo:
`docs/autoware-1.8.0/build-on-aws.md` and `docs/autoware-1.8.0/publish-to-ghcr.md`. Git stores source and
small evidence; registries store compiled images. A second workspace inside one
container remains an alternative described in that repo, not the deployment used
for these submitted recordings.

## 2. Prepare each Pod and runner

Use a GPU-backed display, `/workspace` for persistent results, TCP 22 for SSH,
and optional TCP 5901 for live VNC. Keep credentials in secret/SSH-agent storage.
Take SSH targets from each Pod's current Connect panel; do not reuse a target
after migration/recreation without checking it. Basic proxy SSH does not provide
SCP/SFTP; the wrapper implements verified chunked transfer over that proxy.

Run these read-only checks inside the selected Pod:

```bash
nvidia-smi
df -h /workspace
xdpyinfo -display "${DISPLAY:-:0}" >/dev/null && echo 'Display ready'
git -C ~/autoware rev-parse HEAD
git -C ~/driveguard_ws/src/driveguard rev-parse HEAD
test -f ~/driveguard_ws/install/setup.bash && echo 'Runner built'
test -w /workspace/driveguard-results && echo 'Results writable'
pgrep -af '[A]WSIM-Demo|[e]2e_simulator.launch|[r]ecorded_run.py' || true
```

The selected evidence used runner revision
`4665fab0bb6a3a10a65afb507aaf42f3f08f4d76`. Restore the checkout if a stop removed
files under `/home/dev`. Build only the runner after sourcing the image's stack:

```bash
source /opt/ros/humble/setup.bash
source ~/autoware/install/setup.bash
cd ~/driveguard_ws
colcon build --packages-select driveguard_scenario_runner
source install/setup.bash
```

Before a LiDAR test, check the **installed** launch file for the remap:

```bash
find -L ~/autoware/install -name nebula_node_container.launch.py \
  -exec grep -nH 'DRIVEGUARD_LIDAR_INPUT' {} \;
```

Do not launch a fault run without the patch. A required a manual source edit in
this session; the installed file linked to that source. Preserve a backup and
record such edits separately from the image tag or patch-file inventory. See
[operator context](../../results/driveguard_config_compare/operator-notes.md).

## 3. Run baseline and LiDAR on each configuration

Use the same runner revision, scenario, simulator/map pins, recording settings,
and provisional thresholds. The runner owns AWSIM/Autoware startup and shutdown;
do not prelaunch them or use `--attach` for these evidence runs. First-launch
TensorRT builds can delay engagement. Readiness deadlines are maximum waits,
not fixed sleeps. Stop/start can remove caches on the container disk.

From Windows PowerShell at the local `driveguard` repo root, choose A's target
and profile for an A run, or B's for a B run. Every new experiment needs a fresh
run ID. The following IDs are examples to replace, not rerun instructions:

```powershell
$DGTarget = 'POD_PROXY_USER@ssh.runpod.io'
$DGStack = 'autoware-a'
$DGRunId = 'recorded-a-baseline-NEW'

.\driveguard_config_compare\recording\Invoke-RecordedPodRun.ps1 `
  -SshTarget $DGTarget -StackConfig $DGStack -RunId $DGRunId `
  -WindowVideo -WindowFps 10 -WindowCrf 26 -WindowWidth 1280 `
  -RosBag -BagCompression zstd `
  -TrimVideo -ClipBeforeSeconds 5 -ClipAfterSeconds 5
```

For the fault run, choose a fresh ID such as `recorded-a-lidar-NEW` and pass the
existing scenario explicitly (change the target/profile for B):

```powershell
.\driveguard_config_compare\recording\Invoke-RecordedPodRun.ps1 `
  -SshTarget $DGTarget -StackConfig $DGStack -RunId 'recorded-a-lidar-NEW' `
  -Scenario '/home/dev/driveguard_ws/src/driveguard/driveguard_scenario_runner/scenarios/shinjuku_lidar_dropout.yaml' `
  -WindowVideo -WindowFps 10 -WindowCrf 26 -WindowWidth 1280 `
  -RosBag -BagCompression zstd `
  -TrimVideo -ClipBeforeSeconds 5 -ClipAfterSeconds 5
```

The fault drops top LiDAR for 10 simulated seconds, 30 simulated seconds after
engagement. The stopping threshold is provisional. Run one scenario per Pod at
a time. Separate A/B Pods can run independently, but record differences in load
and environment when interpreting results.

For the **manual route**, transfer the reviewed supervisor, clipping helper,
and camera recorder, run the Linux supervisor in tmux, then prepare clips after
finalization. Exact commands and prerequisites are in
[Recorded Pod runs](recording-guide.md#manual-route-start-from-the-pod-terminal).
Use `run.sh --stack-config ...`; an extra `--` is rejected by argparse.

## 4. Monitor, recover, and preserve downloads

Monitor `status.json` and `runner.log`, `camera.log`, `window.log`, and `rosbag.log`.
Never query a recording's live SQLite database. After an SSH/download failure,
recover with the original ID and export settings, not another test launch:

```powershell
.\driveguard_config_compare\recording\Invoke-RecordedPodRun.ps1 `
  -SshTarget $DGTarget -RunId $DGRunId `
  -DownloadOnly -TrimVideo -ClipBeforeSeconds 5 -ClipAfterSeconds 5
```

Keep the `.part` file; the wrapper resumes and verifies the whole archive. A
supervisor `complete` state describes valid recorded evidence, not necessarily
a passing scenario. A scored failure is valid evidence; `error`/`aborted` needs
investigation and must not substantiate a successful comparison.

The compact export retains originals on the Pod and downloads drive clips,
results/logs, and the full compressed bag. It does not trim bag messages. Older
camera-only recordings need verified media offsets. Stop a Pod only after its
external copy is verified and no needed test remains. Termination deletes its
attached Pod volume; a Pod volume alone is not an independent backup.

## 5. Prepare comparisons locally

Use [Prepare comparison evidence](../../driveguard_config_compare/README.md) for exact commands.
`driveguard_config_compare/prepare_comparison.py` verifies download manifests, selects small
evidence, and calls the existing comparison engine without ROS. It refuses an
existing output directory. The selected evidence is:

| Case | A recording | B recording | Report directory under `results/driveguard_config_compare/` |
| --- | --- | --- | --- |
| Baseline | `recorded-a-full-003` | `recorded-b-full-001` | `baseline` |
| LiDAR | `recorded-a-lidar-001` | `recorded-b-lidar-001` | `lidar-dropout` |

Both pairs passed engine equivalence checks, and all four runs recorded PASS.
Read [the evidence overview](../../results/driveguard_config_compare/README.md), scorecards,
review notes, and provenance together. A's LiDAR run reported 100 dropped scans
but was already at 0 m/s in the sampled second before injection. B was moving
at about 4.09 m/s. Their 0.02 s versus 3.55 s stopping scores are not a
like-for-like braking response comparison. The offline velocity-audit command,
sample CSVs, and source hashes are retained in this repo.

Traffic is unseeded. Do not infer a stack ranking from this single pair, edit
thresholds to produce a pass, or select only the best stop time. Another A trial
with verified movement is needed to demonstrate its response from motion.

## 6. Review changes and prepare the two PRs

Review `git status --short` and diffs in **both** repositories, including local
source changes, documentation, tests, and selected evidence. Keep videos/bags
outside Git and reference the verified external archive hashes. Inspect logs
for credentials and unexpected behavior before staging. Run the relevant runner,
comparison, recording-helper, and environment checks for the final changes.

Only after review/approval, prepare commits in `driveguard` on
`feature/config-comparison` and in `driveguard-env` on `feature/second-autoware`.
Confirm PR #5's current merge/base state before choosing the DriveGuard PR base;
do not assume it remains open. Link the two PRs and describe actual outcomes,
manual patch provenance, unseeded traffic, and the stationary-A fault limitation.
No script in this workflow commits, pushes, opens PRs, or stops Pod billing.
