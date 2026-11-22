# Recorded scenario runs on a Runpod Pod

This workflow records AWSIM's ROS camera while DriveGuard executes a scenario,
with either a manual Pod-terminal command or the Windows wrapper. The wrapper
also downloads a checksummed evidence archive to Windows. Camera MP4 is the default;
AWSIM-window video and selected-topic ROS bags can be enabled. These recordings
are not an interactive AWSIM replay. No Autoware image rebuild
is required. It does not start, stop, or terminate a Pod.

**Autoware A** is the team's commit-pinned reference (`c200559...`): Core
**1.9.0**, Universe **0.52.1**, Launch **0.52.0**. **Autoware B** is the older
Autoware **1.8.0** configuration (`5b27e88...`): Core **1.8.0**, Universe
**0.51.0**, Launch **0.51.0**. A's top-level snapshot has no exact release tag;
see the [GPU runbook](gpu-runbook.md) for full source identities
and the distinction between component tags and overall releases.

## What runs where

- `driveguard_config_compare/recording/recorded_run.py` runs on the Pod. It supervises the camera recorder and
  the existing `run.sh`; the runner owns AWSIM and Autoware launch/cleanup.
- `driveguard_config_compare/recording/Invoke-RecordedPodRun.ps1` runs on the laptop. It stages the two helper
  scripts, submits the supervisor in tmux, waits, downloads, and verifies evidence.
- `driveguard-env/scripts/record_ros_camera.py` is the camera recorder, maintained
  in the separate environment repo. It is transferred as a helper by default;
  the current image is not assumed to contain it.

New-run mode uploads helper code and starts a real test. Check/download mode
(`-DownloadOnly`) never starts a new test. Neither mode changes image pins, builds
Autoware, modifies the runner checkout, installs software, or stops Pod billing.

## Prerequisites and first-use checks

The Pod must already be running with the correct A or B image, GPU display `:0`,
ROS dependencies, `python3`, `tmux`, `ffprobe`, `pgrep`, `tar`, `dd`, and `base64`.
The user needs a writable `/workspace/driveguard-results`. The cloned DriveGuard
workspace must already be built, and A/B source identity must match the profile.
LiDAR faults additionally require the installed stack-side LiDAR remap patch.
Confirm that patch before running a fault; recording does not supply it.

In a Pod terminal, check without starting a scenario:

```bash
git -C ~/driveguard_ws/src/driveguard rev-parse HEAD
test -f ~/driveguard_ws/install/setup.bash && echo 'Runner built'
test -w /workspace/driveguard-results && echo 'Results writable'
for tool in tmux ffprobe pgrep tar dd base64 xdpyinfo; do command -v "$tool"; done
xdpyinfo -display :0 >/dev/null && echo 'Display ready'
```

If a prerequisite is missing, resolve it explicitly before retrying. Do not launch
AWSIM or Autoware manually; the supervisor refuses an already running stack. A
file lock also prevents overlapping supervisors owned by the same user, including
runs submitted to different output directories. It cannot prevent an unrelated
user or manually launched process from starting later.

For the Windows wrapper, use an SSH client and an SSH agent with the existing encrypted private
key unlocked. First verify an ordinary interactive proxy connection works.
`ssh-add "$HOME/.ssh/driveguard_runpod"` loads the key into an already running agent
and prompts for the passphrase locally. Enabling/configuring an agent service is
a separate system-administration step; this script does not do it. Never put the
passphrase in script arguments, source, or chat. Batch-mode automation cannot use
an encrypted key without a compatible unlocked agent. Host-key verification stays
enabled; validate an unfamiliar host key through your normal trusted process.

## Choose how to launch

Both routes use the same Linux supervisor and scenario runner. Windows testing
is needed for the PowerShell wrapper only; the scenario, recorder, and Linux
supervisor can run and be tested on the Pod.

| Route | Launch and monitoring | Evidence transfer |
| --- | --- | --- |
| Manual Pod terminal | Run the Python supervisor inside tmux | Transfer the archive through a supported channel, or use the wrapper's download-only mode |
| Windows wrapper | PowerShell stages helpers, starts tmux, and monitors status | Automatically archives, downloads, and verifies SHA-256 |

Neither route rebuilds Autoware. Both require the runner workspace to be installed
first. Do not run both routes simultaneously on the same Pod.

## Manual route: start from the Pod terminal

First transfer the reviewed `driveguard/driveguard_config_compare/recording/recorded_run.py` and
`driveguard-env/scripts/record_ros_camera.py` to the Pod. For this example, place
them in `/workspace/driveguard-results/tools/`. These are files from two separate
repositories. A clone of the pinned runner revision alone does not include
uncommitted recording helpers. Use Linux line endings and verify the transferred
files against your local copies. This step is separate from building the runner.

Check the helper paths, then open a named tmux session:

```bash
test -f /workspace/driveguard-results/tools/recorded_run.py
test -f /workspace/driveguard-results/tools/record_ros_camera.py
tmux new-session -s dg-b-manual-001
```

Inside that session, run the following B baseline. Use a fresh run ID for each
experiment. For A, use `autoware-a` and a distinct A run ID on the A Pod.

```bash
python3 /workspace/driveguard-results/tools/recorded_run.py \
  --repo /home/dev/driveguard_ws/src/driveguard \
  --workspace /home/dev/driveguard_ws \
  --recorder /workspace/driveguard-results/tools/record_ros_camera.py \
  --stack-config autoware-b \
  --output-root /workspace/driveguard-results \
  --run-id recorded-b-manual-001 \
  > /workspace/driveguard-results/recorded-b-manual-001.supervisor.log 2>&1
```

The command stays in the foreground inside tmux. Detach with **Ctrl+B**, then
**D**; reconnect with `tmux attach -t dg-b-manual-001`. From another Pod shell:

```bash
cat /workspace/driveguard-results/recorded-b-manual-001/status.json
tail -n 20 /workspace/driveguard-results/recorded-b-manual-001/runner.log
tail -n 20 /workspace/driveguard-results/recorded-b-manual-001.supervisor.log
```

Do not launch AWSIM or Autoware separately. The supervisor invokes the runner,
which starts and shuts down both applications. Preflight errors can appear only
in the supervisor log if the run directory has not yet been created.

After the supervisor exits and the final status is available, either use the
wrapper with `-DownloadOnly` and `-RunId 'recorded-b-manual-001'`, or manually
create an archive with a new, unused archive name:

```bash
tar -czf /workspace/driveguard-results/recorded-b-manual-001.tar.gz \
  -C /workspace/driveguard-results \
  recorded-b-manual-001 recorded-b-manual-001.supervisor.log
tar -tzf /workspace/driveguard-results/recorded-b-manual-001.tar.gz
sha256sum /workspace/driveguard-results/recorded-b-manual-001.tar.gz
```

For a fully manual transfer, use a channel supported by your Pod connection and
compare the downloaded file's SHA-256 with this remote value. Basic Runpod proxy
SSH does not provide SCP/SFTP; do not assume `scp` will work with that address.
The wrapper's download-only route handles that proxy limitation and can retrieve
a manually launched run. Keep the Pod evidence until the external copy is verified.

## Wrapper route: start a recorded baseline from Windows

Run in PowerShell at the local `driveguard` repository root, with the current
Runpod proxy target copied from Connect (the example target is a placeholder):

```powershell
.\driveguard_config_compare\recording\Invoke-RecordedPodRun.ps1 `
  -SshTarget 'POD_PROXY_USER@ssh.runpod.io' `
  -StackConfig autoware-a `
  -RunId 'recorded-a-baseline-001'
```

By default the script reads the camera recorder from the sibling local
`driveguard-env` repo. Override `-LocalRecorder` if the repos are elsewhere. It
uploads LF-normalized copies of that recorder and the supervisor to
`/workspace/driveguard-results/.recording-tools/<RunId>/`. Existing helper/run IDs
are not overwritten. The original local sources are unchanged. Use a new ID for
a new experiment, never to hide or automatically retry an ambiguous SSH failure.

The runner source is expected at `/home/dev/driveguard_ws/src/driveguard`, and its
built workspace at `/home/dev/driveguard_ws`. Override `-RemoteRepo` and
`-RemoteWorkspace` if different. `-RemoteSupervisor` and `-RemoteRecorder` select
existing remote helper files instead of staging those files from the laptop.
Supported remote paths are absolute and contain only letters, digits, underscores,
hyphens, slashes, and dots. Paths with spaces are deliberately rejected.

The supervisor checks imports/display before starting the camera recorder. It
then invokes `run.sh` in launch mode and finalizes the recorder with SIGINT after
the runner ends. On timeout/interruption it signals only process groups it
created, allowing 60 seconds for cleanup before escalation to SIGKILL. This covers
the runner's normal separate AWSIM/Autoware shutdown waits. If the runner must be
forcibly killed, detached stack processes can survive: inspect the Pod before any
retry. Do not use a global kill command to remove unrelated workloads. The default
wall-clock deadline is 5,400 seconds; it is separate from the scenario's simulated
time limits. Forced kills may leave incomplete evidence, so failures remain failures.

The supervisor passes an absolute stack-profile YAML path from the runner repo.
This avoids the pinned runner interpreting the bare name `autoware-b` as the
existing workspace directory when tmux starts in `/home/dev`. The pinned runner
code itself is unchanged.

## Monitor and recover without starting another test

From a separate Pod shell:

```bash
cat /workspace/driveguard-results/recorded-a-baseline-001/status.json
tail -n 20 /workspace/driveguard-results/recorded-a-baseline-001/runner.log
tmux ls
```

Startup errors before a run directory is created appear in
`/workspace/driveguard-results/<RunId>.supervisor.log`. No directory or final status
does not imply it is safe to launch a duplicate. Inspect tmux and process state.
Do not delete a live lock file to bypass a busy check.

If the laptop disconnects, the tmux job continues. Reconnect and run:

```powershell
.\driveguard_config_compare\recording\Invoke-RecordedPodRun.ps1 `
  -SshTarget 'POD_PROXY_USER@ssh.runpod.io' `
  -RunId 'recorded-a-baseline-001' `
  -DownloadOnly
```

This waits for the existing run and downloads it. Partial downloads resume by
byte offset and the entire archive is verified against the remote SHA-256.
Each download chunk is attempted up to three times at the same byte offset if
its SSH response fails validation. Failed chunks are never appended. If retries
are exhausted, use the same command with `-DownloadOnly` and the original run ID,
backup root, and any trimming options; the partial file is retained. Submission
and export commands are not automatically retried.
A checksum mismatch retains the partial file for inspection; preserve/rename
that file or use another backup directory before a clean retry. A local wait
timeout does not cancel the remote test. A supervisor killed with SIGKILL cannot
write a final status; manual inspection is needed in that case.

## Evidence and interpretation

```text
/workspace/driveguard-results/<RunId>/
  request.json                 # profile, source revision/status, requested limits
  requested-scenario.yaml
  recorded_run.py              # supervisor copy used
  camera-recorder.py           # recorder copy used
  status.json                  # running / complete / failed
  runner.log
  camera.log
  camera/camera.mp4
  results/<runner-run-id>/     # result.json, scenario.yaml, AWSIM/Autoware logs
```

`complete` means a valid scored run plus a finalized video with readable frames.
It does not mean the scenario passed. A runner exit of 1 and a scored failure
verdict remain valid evidence. Setup errors, aborted runs, missing results, and
unreadable/no-frame recordings produce `failed`. Failed evidence is also downloaded
when final status exists. The default is video only, not a large PNG sequence.
`runner_error`, `runner_result`, and `video_error` are recorded independently;
when both fail, the runner failure is the primary `error`. Review both logs.

The archive includes this directory and `<RunId>.supervisor.log`. Local backups
default to `~/OneDrive/Documents/DriveGuard-backups/<RunId>/`, containing the
verified `recording-bundle.tar.gz` and `download-manifest.json`. Override
`-BackupRoot` to avoid OneDrive or use another disk. The script does not
automatically extract archives. To inspect and extract a verified archive:

```powershell
tar -tzf 'PATH\recording-bundle.tar.gz'
tar -xzf 'PATH\recording-bundle.tar.gz' -C 'EXISTING_DESTINATION_FOLDER'
```

Basic Runpod SSH does not support SCP/SFTP, so this wrapper uses Base64 chunks over
PTY SSH. This adds transfer overhead and a connection per chunk, and is suitable
for modest recordings; it is not a high-throughput bulk storage system. SSH
protects the transport, Base64 does not encrypt it. Keep the laptop awake and
network connected during monitoring/download, or recover with `-DownloadOnly`.

Preserve evidence before stopping/terminating a Pod. `/workspace` persists across
stops on the configured volume, but a Pod volume is not an independent external
backup. Helper scripts under `/workspace` survive stops; a runner cloned under
`/home/dev` may need restoring and rebuilding. No process here stops the Pod or
changes billing. Review private source, logs, and video before sharing.

## B and fault scenarios

Use the same runner revision, scenario, recorder settings, and test conditions on
A and B. Select `-StackConfig autoware-b` only on a correctly prepared B workspace.
For the existing LiDAR scenario, also pass:

```powershell
-Scenario '/home/dev/driveguard_ws/src/driveguard/driveguard_scenario_runner/scenarios/shinjuku_lidar_dropout.yaml'
```

For the manual route, use `--stack-config autoware-b` and the equivalent
`--scenario /home/dev/driveguard_ws/src/driveguard/driveguard_scenario_runner/scenarios/shinjuku_lidar_dropout.yaml`.

Keep thresholds unchanged between the pair, and report their provisional status.
Use the nested `results/<runner-run-id>` directories as inputs to `compare_runs`.

## Recording and compression scope

Both routes always capture the ROS camera MP4 and runner evidence. Enable extra
recordings explicitly. Use the same settings for paired A/B experiments.

| Purpose | Manual supervisor option | Windows wrapper option | Default |
| --- | --- | --- | --- |
| Record AWSIM window | `--window-video` | `-WindowVideo` | Off |
| Window title to find | `--window-title AWSIM` | `-WindowTitle AWSIM` | AWSIM |
| Window frames per second | `--window-fps 10` | `-WindowFps 10` | 10 |
| H.264 quality | `--window-crf 26` | `-WindowCrf 26` | 26 |
| Output width | `--window-width 1280` | `-WindowWidth 1280` | 0: preserve window size |
| Record selected ROS topics | `--rosbag` | `-RosBag` | Off |
| Lossless bag compression | `--bag-compression zstd` | `-BagCompression zstd` | none |
| Replace topic set | Repeat `--bag-topic /topic` | `-BagTopic '/topic1','/topic2'` | Eight topics below |

For example, append these options to the manual supervisor command **before** its
output redirection (use a fresh run ID):

```bash
--window-video --window-fps 10 --window-crf 26 --window-width 1280 \
--rosbag --bag-compression zstd
```

Equivalent Windows launch from the local `driveguard` root:

```powershell
.\driveguard_config_compare\recording\Invoke-RecordedPodRun.ps1 `
  -SshTarget 'POD_PROXY_USER@ssh.runpod.io' `
  -StackConfig autoware-b `
  -RunId 'recorded-b-full-001' `
  -WindowVideo -WindowFps 10 -WindowCrf 26 -WindowWidth 1280 `
  -RosBag -BagCompression zstd
```

Window recording requires FFmpeg with `libx264`, X11 `window_id` capture support,
and `xwininfo`. The supervisor checks these before launching. It waits up to 300
seconds for the named AWSIM window, captures that window, and checks readable
frames after finalization. Keep the window visible and its size stable; X11
capture can be affected by occlusion, minimization, or resizing. Capture ends when
the window closes, which can occur during normal runner cleanup. Frame validation
does not prove that every moment of the drive is visible; review the video.

Higher CRF means smaller files and lower visual quality (valid range 0â€“51).
Lower FPS and a smaller even output width also reduce size. Encoding uses two
CPU threads and the `veryfast` preset. These settings affect the window video;
the existing camera recorder retains its own encoding. Manual `--fps` controls
camera sampling (default 5); the wrapper currently retains that default.

The default bag topics are:

```text
/clock
/vehicle/status/velocity_status
/sensing/imu/imu_data
/sensing/gnss/pose
/api/vehicle/kinematics
/api/routing/state
/api/operation_mode/state
/perception/traffic_light_recognition/traffic_signals
```

Raw camera and LiDAR streams are excluded to control size. A custom topic list
replaces this entire set. ROS bag recording requires the ROS 2 bag CLI, SQLite3
storage plugin, and PyYAML; zstd additionally requires `rosbag2_compression_zstd`.
The recorder uses file compression, so finalization can take extra time and disk
space. Allow room for the bag, compressed files, and the download archive. No
packages are installed automatically.

All requested topics must have nonzero message counts in finalized metadata, and
the referenced bag files must exist and be nonempty. Otherwise evidence status is
`failed`, while the scenario result is retained independently. Inspect `rosbag.log`
for discovery/QoS or compression errors. This checks bag metadata and files, not
the semantics of every message. Validate a real bag with `ros2 bag info` and a
controlled playback before relying on it for analysis; selected topics cannot
reconstruct Unity's full world or replay an interactive AWSIM drive.

Do not query or open the SQLite database while the recorder is writing. Even a
read-only SQLite connection can hold locks that conflict with the recording
writer. Monitor the recorder log during the run; inspect bag contents after the
recorder has exited and finalized its files.

Additional evidence appears inside the same run directory and archive:

```text
awsim-window.mp4
window.log
rosbag.log
rosbag/metadata.yaml
rosbag/*.db3             # or *.db3.zstd when compressed
```

`request.json` records selected options and topics. `status.json` adds
`recordings` summaries and `recording_errors`. Requested extra recordings must
validate for `complete` status. On interruption, the supervisor signals its owned
recording groups so they can finalize; forced cleanup can still leave incomplete
files. Preserve failures for inspection.

The wrapper uses gzip-compressed tar for transfer. Gzip may save little space on
H.264 MP4s or zstd-compressed bags. Zstd is lossless for ROS messages; CRF is lossy
for video. The implementation follows [FFmpeg X11 capture documentation](https://ffmpeg.org/ffmpeg-devices.html#x11grab)
and [ROS 2 Humble rosbag2 documentation](https://github.com/ros2/rosbag2/blob/humble/README.md).
Live A validation is recorded below. Validate the same options on B before
collecting or interpreting a new A/B evidence pair.

## Download only the driving video interval

Optional trimming runs on the Pod after recording has finalized. It creates
separate H.264 clips from five seconds before engagement to five seconds after
the runner starts shutdown. For a passing run this includes the final pose;
for a scored failure it ends around the end of driving, not an unreached goal.
Margins are clamped to the footage available. Original videos stay on the Pod.
This saves laptop storage and transfer time; retaining originals plus clips
uses additional Pod storage until you explicitly choose to remove originals.

For a new run, add `-TrimVideo` to the Windows launch. For an existing completed
run, no new scenario is needed:

```powershell
.\driveguard_config_compare\recording\Invoke-RecordedPodRun.ps1 `
  -SshTarget 'POD_PROXY_USER@ssh.runpod.io' `
  -RunId 'recorded-a-full-002' `
  -DownloadOnly -TrimVideo `
  -ClipBeforeSeconds 5 -ClipAfterSeconds 5 -ClipCrf 26
```

The wrapper stages a separate clipping helper, creates a compact archive, then
uses the same resumable download and SHA-256 verification. The compact archive
contains clips, clipping provenance, results, logs, timing data, and the full ROS
bag if present. It excludes original MP4s and PNG sequences. ROS bags are not
trimmed. Source `status.json` continues to describe the original recording;
`clips/<settings>/manifest.json` describes the exported clips and any omissions.

The original full archive and compact archive have separate paths. With default
clip settings, local files go under:

```text
DriveGuard-backups/<RunId>/clips-pre5-post5-crf26/
  recording-bundle.tar.gz
  download-manifest.json
```

Manual Pod workflow: transfer the reviewed `driveguard_config_compare/recording/clip_recording.py` helper
alongside the other tools, wait for `status.json` to say `complete`, then run:

```bash
python3 /workspace/driveguard-results/tools/clip_recording.py \
  /workspace/driveguard-results/recorded-a-full-002 \
  --before 5 --after 5 --crf 26
```

It prints the compact archive path, size, and SHA-256. Transfer and verify that
archive using your supported transfer method, or use the wrapper's matching
`-DownloadOnly -TrimVideo` settings to retrieve the prepared archive. The helper
refuses to overwrite an existing clip directory. A completed compact archive is
reused by the wrapper for download recovery. If export fails partway through,
inspect its FFmpeg logs and partial files before trying again; preserve them and
choose another settings combination rather than blindly overwriting evidence.

Future camera recordings write `camera/timing.jsonl`, mapping each encoded frame
to its capture time. The supervisor writes `events.json` when it observes runner
milestones (polled every 0.2 seconds; scheduling can add delay). Window capture
records the X11 wall-clock origin in `window.log`. These timestamps align clips
without assuming that a camera video's duration equals elapsed wall time. Camera
clips retain the original sampling/gaps; they are not retimed into a full replay.
The runner package and its pinned revision do not change.

For older window recordings, the helper can use the recorded FFmpeg input clock
and UTC runner-log milestones, with one-second log precision. Older camera
recordings without the sidecar cannot be aligned automatically. When an aligned
window video exists, the compact export omits that legacy camera and reports the
omission. A camera-only legacy run, such as the earlier B baseline, requires
offsets verified by watching its original video:

```bash
# Example offsets only: replace with verified media times, including margins.
python3 /workspace/driveguard-results/tools/clip_recording.py \
  /workspace/driveguard-results/recorded-b-baseline-002 \
  --camera-start-seconds 120 --camera-end-seconds 300
```

The equivalent wrapper options are `-CameraClipStartSeconds 120
-CameraClipEndSeconds 300`, together with `-DownloadOnly -TrimVideo`. Manual
offsets are used directly; the before/after margins are not applied a second
time. These example numbers are not established offsets for B.

Clipping requires FFmpeg/ffprobe with `libx264`; it re-encodes for accurate cuts,
with two encoder threads and default CRF 26. Originals remain unchanged. No
Autoware rebuild is needed. Review the clip around engagement and the final
pose before using it as presentation evidence. See [FFmpeg seek documentation](https://ffmpeg.org/ffmpeg.html#Main-options).

The live A export from `recorded-a-full-002` produced a 175-second window clip
(1,750 readable frames) with these default margins. Start/end sample frames
showed the stationary pre-engagement vehicle and the stopped final pose. Its
compact bundle is 64,612,010 bytes versus the original 268,013,197-byte full
bundle. The legacy camera was explicitly omitted because it has no sidecar;
its original remains available. This size comparison includes that omission,
not just removal of startup frames. The selected replacement baseline and LiDAR runs later included per-frame
sidecar alignment for their camera clips, as recorded in their clipping manifests.
The live compact archive was downloaded and SHA-256 verified; listing confirmed
the clipped video, clipping manifest, full bag, and results/logs, with original
MP4s excluded. No scenario rerun was needed for this export.

## Validation limits

The supplied Linux tests exercise process cleanup, recorder failure, timeouts,
and evidence status with test subprocesses. They do not validate ROS, AWSIM,
Autoware, real video encoding, SSH-agent compatibility, or a Runpod run. Run the
first real baseline only after reviewing prerequisites; inspect its video and
result before using this workflow for further experiments.

```bash
python3 -B -m unittest discover -s driveguard_config_compare/tests -p test_recorded_run.py -v
```

The Windows protocol test replaces SSH with an offline fixture and checks helper
staging, one launch, download-only recovery, partial resume, and SHA-256 verification:

```powershell
.\driveguard_config_compare\tests\test_RecordedPodRun.ps1
```

These fixtures validate orchestration/transfer logic, not a real SSH proxy or MP4.

The first live B attempt (`recorded-b-baseline-001`) failed before simulation:
the pinned runner resolved the bare stack name to a directory. Video validation
also failed, and Windows PowerShell treated SSH's normal stderr closure message
as a terminating error. The local fixes pass an absolute profile, capture stderr
while still enforcing SSH exit status/response markers, and preserve both errors.
The separate camera import check passed (NumPy 1.21.5); no package change was
required. A subsequent download attempt exposed PTY control sequences in the
plain-text JSON response. Responses are now Base64-encoded inside the frame,
and emitted without a prompt between the frame and payload. A real read-only
status request through Runpod's SSH proxy decoded successfully after this fix.
A complete live download was subsequently verified for the failed A attempt
described below, and the corrected A baseline passed. Preserve failed runs
instead of overwriting them.

### Live A validation

`recorded-a-full-002` completed on 2026-11-16 UTC using runner revision
`4665fab0bb6a3a10a65afb507aaf42f3f08f4d76` and verified A commit
`c2005594240cc60d7e143f4ddbbb5d266a8ee019`. The Windows wrapper launched the
baseline with window video at 10 FPS, CRF 26, width 1280, and the default eight
bag topics with zstd file compression.

- Scenario: `pass`; 415.57 m traveled in 163.36 simulated seconds; final goal
  distance 0.73 m. MRM transitions remain in the result and require review.
- Supervisor: `complete`, runner exit 0, no recording validation errors.
- Window video: 11,806 readable frames; camera video: 2,423 readable frames.
- Bag: 126,339 messages, with nonzero counts for all eight requested topics.
  A disposable copy was decompressed and read fully with ROS's compression
  reader; counts matched metadata and a sample from each topic deserialized.
- A frame extracted from the finalized window MP4 visibly contained AWSIM's
  driving view. This is a sample check, not a review of every video frame.
- The complete 268,013,197-byte archive was downloaded and SHA-256 verified.
  Listing the archive confirmed both MP4s and the compressed bag data/metadata
  among its 24 members. The archive was retained without automatic extraction.

The preceding `recorded-a-full-001` was aborted after a live read-only SQLite
inspection coincided with a recorder `database is locked` exception. Do not
repeat that inspection while recording. Its failed evidence was retained and
downloaded with a verified SHA-256. The retry used a fresh directory.

The live launch also exposed a Windows recorder-path default issue: the wrapper
now resolves the sibling environment repo path after parameter binding. No
Autoware rebuild was needed. This validates the wrapper route on A; the manual
route shares the supervisor but has not been separately exercised end to end.
