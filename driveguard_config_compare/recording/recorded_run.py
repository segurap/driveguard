#!/usr/bin/env python3
"""Run a scenario with camera video and optional AWSIM-window video/ROS bag on Linux."""
import argparse
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import re
from datetime import datetime, timezone

DEFAULT_BAG_TOPICS = [
    '/clock', '/vehicle/status/velocity_status', '/sensing/imu/imu_data',
    '/sensing/gnss/pose', '/api/vehicle/kinematics', '/api/routing/state',
    '/api/operation_mode/state', '/perception/traffic_light_recognition/traffic_signals',
]


def bag_command(directory, topics, compression):
    command = ['ros2', 'bag', 'record', '--storage', 'sqlite3',
               '--output', str(directory / 'rosbag')]
    if compression == 'zstd':
        command += ['--compression-mode', 'file', '--compression-format', 'zstd']
    return command + topics


def window_command(directory, fps, crf, width, title):
    # Wait for the window that the runner will create, then replace this shell
    # with FFmpeg so SIGINT finalizes the MP4 in the owned process group.
    script = '''set -e
deadline=$((SECONDS + 300))
while ! info=$(xwininfo -name "$1" 2>/dev/null); do
  if [ "$SECONDS" -ge "$deadline" ]; then echo 'AWSIM window not found' >&2; exit 2; fi
  sleep 1
done
id=$(printf '%s\\n' "$info" | sed -n 's/.*Window id: \\(0x[0-9a-fA-F]*\\).*/\\1/p')
test -n "$id"
exec ffmpeg -nostdin -n -f x11grab -use_wallclock_as_timestamps 1 -framerate "$2" -window_id "$id" -i "$DISPLAY" \\
  -an -vf "$4" -c:v libx264 -threads 2 -preset veryfast -crf "$3" \\
  -pix_fmt yuv420p -movflags +faststart "$5"
'''
    scale = f'scale={width}:-2' if width else 'scale=trunc(iw/2)*2:trunc(ih/2)*2'
    return ['bash', '-c', script, 'awsim-window', title, str(fps), str(crf),
            scale, str(directory / 'awsim-window.mp4')]


def validate_bag(workspace, directory, topics, env):
    # ROS's environment supplies PyYAML. Require every requested topic to have
    # messages, rather than silently accepting an empty or partially useful bag.
    code = '''import json, pathlib, sys, yaml
p = pathlib.Path(sys.argv[1])
m = yaml.safe_load((p / 'metadata.yaml').read_text())['rosbag2_bagfile_information']
counts = {t['topic_metadata']['name']: t['message_count'] for t in m['topics_with_message_count']}
missing = [t for t in sys.argv[2:] if counts.get(t, 0) <= 0]
for item in m['relative_file_paths']:
    path = (p / item).resolve()
    if not path.is_relative_to(p.resolve()) or not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError('Missing or invalid bag data file')
if not m['relative_file_paths'] or missing:
    raise RuntimeError('Bag has missing/empty requested topics: ' + ', '.join(missing))
print(json.dumps({'message_count': m['message_count'], 'topic_counts': counts}))
'''
    result = subprocess.run(ros_command(workspace, ['python3', '-c', code,
                            str(directory / 'rosbag'), *topics]), env=env,
                            capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return json.loads(result.stdout)


def write_status(directory, **values):
    values['updated_at'] = datetime.now(timezone.utc).isoformat()
    temporary = directory / 'status.json.tmp'
    temporary.write_text(json.dumps(values, indent=2) + '\n')
    temporary.replace(directory / 'status.json')


def stop_group(process, grace=60):
    """Signal only a process group created by this supervisor, then reap its leader."""
    if process is None:
        return
    try:
        os.killpg(process.pid, signal.SIGINT)
    except ProcessLookupError:
        process.wait()
        return
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        process.poll()
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            process.wait()
            return
        time.sleep(0.1)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def probe_video(path):
    result = subprocess.run([
        'ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v:0',
        '-show_entries', 'stream=nb_read_frames', '-of', 'json', str(path),
    ], capture_output=True, text=True, timeout=60, check=True)
    streams = json.loads(result.stdout).get('streams', [])
    if not streams or not any(int(s.get('nb_read_frames', 0)) > 0 for s in streams):
        raise RuntimeError('Camera recording contains no readable video frames')
    return streams


def runner_command(repo, stack_config, directory):
    repo = repo.resolve()
    profile = repo / 'driveguard_scenario_runner/driveguard_scenario_runner/configs' / f'{stack_config}.yaml'
    return ['bash', str(repo / 'driveguard_scenario_runner/run.sh'),
            '--stack-config', str(profile), '--results-dir', str(directory / 'results')]


def observe_events(directory, events):
    """Observe runner milestones without changing the pinned runner package."""
    log = (directory / 'runner.log').read_text(errors='replace')
    for key, marker in (('engaged', 'Engaged, driving'),
                        ('driving_ended', 'Shutting down Autoware and AWSIM')):
        if key not in events and re.search(r'^\[\d\d:\d\d:\d\d\] ' + re.escape(marker), log, re.M):
            events[key] = {'unix_s': time.time(), 'monotonic_s': time.monotonic(),
                           'source': 'supervisor observation; polling interval 0.2s'}
            temporary = directory / 'events.json.tmp'
            temporary.write_text(json.dumps(events, indent=2) + '\n')
            temporary.replace(directory / 'events.json')


def supervise(directory, runner_command, recorder_command, *, env=None,
              timeout=5400, probe=probe_video, stop_grace=60,
              extra_recorders=None, extra_validate=None):
    """Independent process orchestration; ROS setup and preflight happen in main."""
    runner = recorder = None
    runner_exit = None
    error = None
    runner_error = video_error = None
    result = None
    streams = None
    extras = {}
    recording_errors = {}
    recording_details = {}
    events = {}
    write_status(directory, state='running', runner_exit=None)
    try:
        with ExitStack() as files:
            camera_log = files.enter_context((directory / 'camera.log').open('wb'))
            runner_log = files.enter_context((directory / 'runner.log').open('wb'))
            for name, command in (extra_recorders or {}).items():
                log = files.enter_context((directory / f'{name}.log').open('wb'))
                extras[name] = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                                env=env, start_new_session=True)
            recorder = subprocess.Popen(recorder_command, stdout=camera_log,
                                        stderr=subprocess.STDOUT, env=env,
                                        start_new_session=True)
            # Catch immediate import/CLI failures before launching the simulator.
            time.sleep(0.5)
            if recorder.poll() is not None:
                raise RuntimeError('Recorder exited before the run; inspect camera.log')
            for name, process in extras.items():
                if process.poll() is not None:
                    raise RuntimeError(f'{name} recorder exited before the run; inspect {name}.log')
            runner = subprocess.Popen(runner_command, stdout=runner_log,
                                      stderr=subprocess.STDOUT, env=env,
                                      start_new_session=True)
            deadline = time.monotonic() + timeout
            while runner.poll() is None:
                observe_events(directory, events)
                if recorder.poll() is not None:
                    raise RuntimeError('Recorder exited during the run; inspect camera.log')
                # The AWSIM window can close during the runner's normal cleanup.
                # Its final video is checked below. The ROS bag must stay alive.
                if 'rosbag' in extras and extras['rosbag'].poll() is not None:
                    raise RuntimeError('ROS bag recorder exited during the run; inspect rosbag.log')
                if time.monotonic() >= deadline:
                    raise TimeoutError('Run exceeded the wall-clock deadline')
                time.sleep(0.2)
            runner_exit = runner.returncode
            observe_events(directory, events)
            stop_group(runner, stop_grace)
            runner = None
            stop_group(recorder, stop_grace)
            recorder = None
            for process in extras.values():
                stop_group(process, stop_grace)
            extras.clear()
            # Preserve setup failures even when they also prevent a video.
            try:
                results = list((directory / 'results').glob('*/result.json'))
                if len(results) != 1:
                    raise RuntimeError(f'Runner exit {runner_exit}: expected exactly one result.json; inspect runner.log')
                result = json.loads(results[0].read_text())
                if runner_exit not in (0, 1) or result.get('verdict') in (None, 'error', 'aborted'):
                    raise RuntimeError(f'Runner exit {runner_exit}, verdict {result.get("verdict")}: '
                                       f'{result.get("reason") or "inspect runner.log"}')
            except Exception as exc:
                runner_error = f'{type(exc).__name__}: {exc}'
            try:
                streams = probe(directory / 'camera' / 'camera.mp4')
            except Exception as exc:
                video_error = f'{type(exc).__name__}: {exc}'
            error = runner_error or video_error
            for name, validate in (extra_validate or {}).items():
                try:
                    recording_details[name] = validate()
                except Exception as exc:
                    recording_errors[name] = f'{type(exc).__name__}: {exc}'
            error = error or next(iter(recording_errors.values()), None)
    except (Exception, KeyboardInterrupt) as exc:
        error = f'{type(exc).__name__}: {exc}'
    finally:
        # A second interrupt must not skip cleanup or leave the MP4 open.
        old_int = signal.signal(signal.SIGINT, signal.SIG_IGN)
        old_term = signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            stop_group(runner, stop_grace)
            stop_group(recorder, stop_grace)
            for process in extras.values():
                stop_group(process, stop_grace)
        finally:
            signal.signal(signal.SIGINT, old_int)
            signal.signal(signal.SIGTERM, old_term)
    complete = error is None
    write_status(directory, state='complete' if complete else 'failed',
                 runner_exit=runner_exit, error=error, runner_error=runner_error,
                 video_error=video_error, runner_result=result, video_streams=streams,
                 recording_errors=recording_errors, recordings=recording_details,
                 note='A scored scenario failure is evidence; inspect result.json verdict.')
    return 0 if complete else 2


def ros_command(workspace, command):
    # Argument arrays avoid interpolating paths or scenario values into shell code.
    return ['bash', '-c',
            'set -e; source /opt/ros/humble/setup.bash; '
            'source "$HOME/autoware/install/setup.bash"; '
            'source "$1/install/setup.bash"; shift; exec "$@"',
            'recorded-run', str(workspace), *command]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--workspace', type=Path, default=Path.home() / 'driveguard_ws')
    parser.add_argument('--recorder', type=Path,
                        default=Path.home() / 'driveguard-env/scripts/record_ros_camera.py')
    parser.add_argument('--scenario', type=Path)
    parser.add_argument('--stack-config', choices=['autoware-a', 'autoware-b'], default='autoware-a')
    parser.add_argument('--output-root', type=Path, default=Path('/workspace/driveguard-results'))
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--timeout', type=int, default=5400)
    parser.add_argument('--fps', type=float, default=5)
    parser.add_argument('--window-video', action='store_true')
    parser.add_argument('--window-title', default='AWSIM')
    parser.add_argument('--window-fps', type=int, default=10)
    parser.add_argument('--window-crf', type=int, default=26)
    parser.add_argument('--window-width', type=int, default=0, help='Even output width; 0 preserves size')
    parser.add_argument('--rosbag', action='store_true')
    parser.add_argument('--bag-topic', action='append', help='Repeat to replace the default topic set')
    parser.add_argument('--bag-compression', choices=['none', 'zstd'], default='none')
    args = parser.parse_args(argv)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,95}', args.run_id):
        parser.error('run-id must be a safe directory/session name (at most 96 characters)')
    if args.timeout <= 0 or args.fps <= 0:
        parser.error('timeout and fps must be positive')
    if not 1 <= args.window_fps <= 60 or not 0 <= args.window_crf <= 51:
        parser.error('window-fps must be 1..60 and window-crf 0..51')
    if not 0 <= args.window_width <= 8192 or args.window_width % 2 or args.window_width == 2:
        parser.error('window-width must be 0 or an even width from 4 through 8192')
    if (args.bag_topic or args.bag_compression != 'none') and not args.rosbag:
        parser.error('bag options require --rosbag')
    topics = args.bag_topic or DEFAULT_BAG_TOPICS
    if any(not re.fullmatch(r'/[A-Za-z0-9_/]+', topic) for topic in topics):
        parser.error('Invalid bag topic; use absolute ROS topic names')
    args.repo = args.repo.resolve()
    scenario = (args.scenario or args.repo / 'driveguard_scenario_runner/scenarios/'
                'shinjuku_spawn_to_lanelet136.yaml').resolve()
    runner_script = args.repo / 'driveguard_scenario_runner/run.sh'
    command = runner_command(args.repo, args.stack_config, args.output_root / args.run_id)
    profile = Path(command[command.index('--stack-config') + 1])
    for path in (scenario, runner_script, profile, args.recorder, args.workspace / 'install/setup.bash'):
        if not path.is_file():
            parser.error(f'Missing prerequisite: {path}')
    for tool in ('bash', 'ffprobe', 'pgrep', 'xdpyinfo'):
        if not shutil.which(tool):
            parser.error(f'Missing prerequisite tool: {tool}')
    # One cooperating supervisor per user, even if output roots differ.
    lock_path = Path(tempfile.gettempdir()) / f'driveguard-recorded-run-{os.getuid()}.lock'
    with lock_path.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error('Another recorded run is active; inspect it before starting a new one')
        active = subprocess.run(['pgrep', '-af',
                                 '[A]WSIM-Demo-Lightweight.x86_64|[e]2e_simulator.launch.xml'],
                                capture_output=True, text=True)
        if active.returncode != 1:
            parser.error('Simulator/stack processes exist, or process check failed; inspect them first')
        env = os.environ.copy()
        env.update(DISPLAY=env.get('DISPLAY', ':0'), OMP_NUM_THREADS='4', OMP_THREAD_LIMIT='8',
                   OMP_DYNAMIC='FALSE', OMP_MAX_ACTIVE_LEVELS='1', OPENBLAS_NUM_THREADS='4',
                   MKL_NUM_THREADS='4', NUMEXPR_NUM_THREADS='4',
                   RMW_IMPLEMENTATION=env.get('RMW_IMPLEMENTATION', 'rmw_cyclonedds_cpp'),
                   CYCLONEDDS_URI=env.get('CYCLONEDDS_URI',
                                         (Path.home() / 'cyclonedds.xml').as_uri()))
        subprocess.run(['xdpyinfo', '-display', env['DISPLAY']], env=env,
                       stdout=subprocess.DEVNULL, check=True)
        subprocess.run(ros_command(args.workspace, ['python3', '-c',
                       'import rclpy, cv2; from cv_bridge import CvBridge']), env=env, check=True)
        if args.window_video:
            for tool in ('ffmpeg', 'xwininfo', 'sed'):
                if not shutil.which(tool):
                    parser.error(f'Missing window recording tool: {tool}')
            encoders = subprocess.run(['ffmpeg', '-encoders'], capture_output=True, text=True, check=True)
            grab = subprocess.run(['ffmpeg', '-h', 'demuxer=x11grab'], capture_output=True, text=True, check=True)
            if 'libx264' not in encoders.stdout or 'window_id' not in grab.stdout:
                parser.error('FFmpeg needs libx264 and x11grab window_id support')
        if args.rosbag:
            subprocess.run(ros_command(args.workspace, ['ros2', 'bag', 'record', '--help']),
                           env=env, check=True, stdout=subprocess.DEVNULL)
            subprocess.run(ros_command(args.workspace, ['python3', '-c', 'import yaml']),
                           env=env, check=True)
            if args.bag_compression == 'zstd':
                subprocess.run(ros_command(args.workspace, ['python3', '-c',
                    "from ament_index_python.packages import get_package_prefix; "
                    "get_package_prefix('rosbag2_compression_zstd')"]), env=env, check=True)
        directory = args.output_root / args.run_id
        directory.mkdir(parents=True, exist_ok=False)
        (directory / 'camera').mkdir()
        (directory / 'results').mkdir()
        shutil.copy2(scenario, directory / 'requested-scenario.yaml')
        shutil.copy2(Path(__file__), directory / 'recorded_run.py')
        shutil.copy2(args.recorder, directory / 'camera-recorder.py')
        revision = subprocess.run(['git', '-C', str(args.repo), 'rev-parse', 'HEAD'],
                                  capture_output=True, text=True)
        (directory / 'request.json').write_text(json.dumps({
            'stack_config': args.stack_config, 'stack_profile': str(profile), 'scenario': str(scenario),
            'driveguard_commit': revision.stdout.strip() if revision.returncode == 0 else None,
            'repo_status': subprocess.run(['git', '-C', str(args.repo), 'status', '--porcelain'],
                                          capture_output=True, text=True).stdout,
            'timeout_wall_s': args.timeout, 'fps': args.fps,
            'recording': 'ROS camera plus explicitly requested window video/bag; not interactive simulation replay',
            'window_video': args.window_video, 'window_title': args.window_title,
            'window_fps': args.window_fps, 'window_crf': args.window_crf,
            'window_width': args.window_width, 'rosbag': args.rosbag,
            'bag_topics': topics if args.rosbag else [], 'bag_compression': args.bag_compression,
            'camera_timing': 'camera/timing.jsonl',
            'milestone_timing': 'events.json; supervisor-observed wall clock',
        }, indent=2) + '\n')
        env['SCENARIO'] = str(scenario)

        def interrupted(signum, frame):
            raise KeyboardInterrupt(f'signal {signum}')

        signal.signal(signal.SIGTERM, interrupted)
        print(f'Run directory: {directory}', flush=True)
        extra_recorders, extra_validate = {}, {}
        if args.window_video:
            extra_recorders['window'] = window_command(directory, args.window_fps,
                                                       args.window_crf, args.window_width, args.window_title)
            extra_validate['window'] = lambda: probe_video(directory / 'awsim-window.mp4')
        if args.rosbag:
            extra_recorders['rosbag'] = ros_command(args.workspace, bag_command(directory, topics, args.bag_compression))
            extra_validate['rosbag'] = lambda: validate_bag(args.workspace, directory, topics, env)
        return supervise(directory,
                         command,
                         ros_command(args.workspace, ['python3', str(directory / 'camera-recorder.py'),
                                     '--output-dir', str(directory / 'camera'), '--fps', str(args.fps)]),
                         env=env, timeout=args.timeout, extra_recorders=extra_recorders,
                         extra_validate=extra_validate)


if __name__ == '__main__':
    sys.exit(main())
