"""Linux process-lifecycle tests. No ROS, AWSIM, GPU, or real video is simulated."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import os
import subprocess

spec = importlib.util.spec_from_file_location('recorded_run', Path(__file__).resolve().parents[1] / 'recording' / 'recorded_run.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class LifecycleTests(unittest.TestCase):
    def test_milestones_are_observed_once_without_touching_runner(self):
        (self.root / 'runner.log').write_text('[12:00:00] Engaged, driving\n')
        events = {}
        module.observe_events(self.root, events)
        first = events['engaged']['unix_s']
        with (self.root / 'runner.log').open('a') as stream:
            stream.write('[12:03:00] Shutting down Autoware and AWSIM\n')
        module.observe_events(self.root, events)
        self.assertEqual(events['engaged']['unix_s'], first)
        self.assertIn('driving_ended', json.loads((self.root / 'events.json').read_text()))

    def test_bag_command_selects_topics_and_optional_compression(self):
        command = module.bag_command(Path('/tmp/run'), ['/clock', '/api/routing/state'], 'zstd')
        self.assertEqual(command[-2:], ['/clock', '/api/routing/state'])
        self.assertIn('--compression-format', command)
        self.assertNotIn('--compression-format', module.bag_command(Path('/tmp/run'), ['/clock'], 'none'))

    def test_window_command_uses_window_id_and_bounded_encoder_settings(self):
        command = module.window_command(Path('/tmp/run'), 10, 26, 1280, 'AWSIM')
        self.assertIn('-window_id', command[2])
        self.assertIn('exec ffmpeg', command[2])
        self.assertEqual(command[-2], 'scale=1280:-2')
        self.assertEqual(command[-1], '/tmp/run/awsim-window.mp4')

    def test_window_shell_passes_discovered_id_to_ffmpeg(self):
        # Execute the actual generated shell against tool fixtures, including
        # a title with spaces, without requiring a display or an encoder.
        tools = self.root / 'bin'
        tools.mkdir()
        xwininfo = tools / 'xwininfo'
        xwininfo.write_text('#!/bin/sh\nprintf "xwininfo: Window id: 0x1234 test\\n"\n')
        xwininfo.chmod(0o755)
        ffmpeg = tools / 'ffmpeg'
        ffmpeg.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CAPTURE_ARGS"\n')
        ffmpeg.chmod(0o755)
        env = dict(os.environ, PATH=f'{tools}:{os.environ["PATH"]}',
                   DISPLAY=':0', CAPTURE_ARGS=str(self.root / 'args'))
        subprocess.run(module.window_command(self.root, 10, 26, 1280, 'AWSIM Demo'),
                       env=env, check=True, timeout=5)
        args = (self.root / 'args').read_text().splitlines()
        self.assertEqual(args[args.index('-window_id') + 1], '0x1234')
        self.assertEqual(args[args.index('-crf') + 1], '26')

    def test_bag_validator_rejects_missing_topics_and_files(self):
        # Run the actual validator code with a tiny YAML adapter, so tests do
        # not depend on a local ROS/PyYAML installation.
        bag = self.root / 'rosbag'
        bag.mkdir()
        (self.root / 'yaml.py').write_text('import json\nsafe_load = json.loads\n')
        metadata = {'rosbag2_bagfile_information': {
            'topics_with_message_count': [{'topic_metadata': {'name': '/clock'}, 'message_count': 3}],
            'relative_file_paths': ['data.db3'], 'message_count': 3}}
        (bag / 'metadata.yaml').write_text(json.dumps(metadata))
        (bag / 'data.db3').write_bytes(b'fixture data')
        env = dict(os.environ, PYTHONPATH=str(self.root))
        with patch.object(module, 'ros_command', side_effect=lambda ws, cmd: [sys.executable, *cmd[1:]]):
            summary = module.validate_bag(self.root, self.root, ['/clock'], env)
            self.assertEqual(summary['topic_counts']['/clock'], 3)
            with self.assertRaisesRegex(RuntimeError, 'missing/empty'):
                module.validate_bag(self.root, self.root, ['/missing'], env)
            (bag / 'data.db3').unlink()
            with self.assertRaisesRegex(RuntimeError, 'Missing or invalid'):
                module.validate_bag(self.root, self.root, ['/clock'], env)

    def test_b_profile_is_absolute_despite_matching_workspace_directory(self):
        repo = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / 'autoware-b').mkdir()
            command = module.runner_command(repo, 'autoware-b', Path(home) / 'output')
            profile = Path(command[command.index('--stack-config') + 1])
            # The actual runner profile is a file; the name alone would select
            # the workspace directory when launched from this working directory.
            self.assertTrue(profile.is_absolute())
            self.assertTrue(profile.is_file())
            self.assertTrue((Path(home) / 'autoware-b').is_dir())
            self.assertEqual(profile.name, 'autoware-b.yaml')

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / 'camera').mkdir()
        (self.root / 'results/run').mkdir(parents=True)

    def command(self, name, body):
        path = self.root / name
        path.write_text(body)
        return [sys.executable, str(path), str(self.root)]

    def recorder(self):
        return self.command('recorder.py', '''
import signal, sys, time
from pathlib import Path
root = Path(sys.argv[1])
def stopped(sig, frame):
    (root / 'camera/camera.mp4').write_text('finalized fixture')
    raise SystemExit(0)
signal.signal(signal.SIGINT, stopped)
while True: time.sleep(.05)
''')

    def runner(self, exit_code=0, verdict='pass'):
        return self.command('runner.py', f'''
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
(root / 'results/run/result.json').write_text(json.dumps({{'verdict': {verdict!r}}}))
raise SystemExit({exit_code})
''')

    def probe_fixture(self, path):
        self.assertEqual(path.read_text(), 'finalized fixture')
        return [{'nb_read_frames': '1'}]

    def test_success_finalizes_recorder_before_complete_status(self):
        result = module.supervise(self.root, self.runner(), self.recorder(),
                                  probe=self.probe_fixture, stop_grace=1)
        self.assertEqual(result, 0)
        self.assertEqual(json.loads((self.root / 'status.json').read_text())['state'], 'complete')

    def test_extra_recorder_finalized_before_validation(self):
        extra = self.command('extra.py', '''
import signal, sys, time
from pathlib import Path
def stop(sig, frame):
    (Path(sys.argv[1]) / 'bag-finalized').touch()
    raise SystemExit(0)
signal.signal(signal.SIGINT, stop)
while True: time.sleep(.05)
''')
        def validate():
            self.assertTrue((self.root / 'bag-finalized').exists())
            return {'message_count': 10}
        result = module.supervise(self.root, self.runner(), self.recorder(),
                                  probe=self.probe_fixture, stop_grace=1,
                                  extra_recorders={'rosbag': extra}, extra_validate={'rosbag': validate})
        self.assertEqual(result, 0)
        status = json.loads((self.root / 'status.json').read_text())
        self.assertEqual(status['recordings']['rosbag']['message_count'], 10)

    def test_requested_recording_validation_failure_fails_evidence(self):
        def invalid():
            raise RuntimeError('missing requested topic')
        result = module.supervise(self.root, self.runner(), self.recorder(),
                                  probe=self.probe_fixture, stop_grace=1,
                                  extra_validate={'rosbag': invalid})
        self.assertEqual(result, 2)
        status = json.loads((self.root / 'status.json').read_text())
        self.assertIn('missing requested topic', status['recording_errors']['rosbag'])

    def test_broken_extra_recorder_prevents_scenario_launch(self):
        result = module.supervise(self.root, self.runner(), self.recorder(), stop_grace=1,
                                  extra_recorders={'rosbag': self.command('badbag.py', 'raise SystemExit(2)')})
        self.assertEqual(result, 2)
        self.assertFalse((self.root / 'results/run/result.json').exists())

    def test_scored_failure_is_preserved_as_complete_evidence(self):
        result = module.supervise(self.root, self.runner(1, 'fail_no_stop'), self.recorder(),
                                  probe=self.probe_fixture, stop_grace=1)
        status = json.loads((self.root / 'status.json').read_text())
        self.assertEqual(result, 0)
        self.assertEqual(status['runner_exit'], 1)
        self.assertEqual(status['state'], 'complete')

    def test_recorder_import_failure_does_not_launch_runner(self):
        recorder = self.command('broken.py', 'raise SystemExit(2)')
        result = module.supervise(self.root, self.runner(), recorder, stop_grace=1)
        self.assertEqual(result, 2)
        self.assertFalse((self.root / 'results/run/result.json').exists())

    def test_timeout_interrupts_runner_and_finalizes_recorder(self):
        runner = self.command('slow.py', '''
import signal, sys, time
from pathlib import Path
root=Path(sys.argv[1])
def stop(sig, frame):
    (root/'runner-stopped').touch()
    raise SystemExit(2)
signal.signal(signal.SIGINT, stop)
(root/'runner-ready').touch()
while True: time.sleep(.05)
''')
        observe_events = module.observe_events

        def wait_for_runner(directory, events):
            # Exercise timeout cleanup after the child has installed its handler.
            deadline = time.monotonic() + 5
            while not (self.root / 'runner-ready').exists():
                if time.monotonic() >= deadline:
                    raise RuntimeError('Runner fixture did not install its signal handler')
                time.sleep(.02)
            observe_events(directory, events)

        with patch.object(module, 'observe_events', side_effect=wait_for_runner):
            result = module.supervise(self.root, runner, self.recorder(), timeout=.4,
                                      probe=self.probe_fixture, stop_grace=1)
        self.assertEqual(result, 2)
        self.assertTrue((self.root / 'runner-stopped').exists())
        self.assertTrue((self.root / 'camera/camera.mp4').exists())
        self.assertIn('TimeoutError', json.loads((self.root / 'status.json').read_text())['error'])

    def test_video_validation_failure_is_not_reported_as_success(self):
        def bad_video(path):
            raise RuntimeError('unreadable video')
        result = module.supervise(self.root, self.runner(), self.recorder(),
                                  probe=bad_video, stop_grace=1)
        self.assertEqual(result, 2)
        self.assertEqual(json.loads((self.root / 'status.json').read_text())['state'], 'failed')

    def test_runner_failure_remains_primary_when_video_also_fails(self):
        def bad_video(path):
            raise RuntimeError('no frames')
        result = module.supervise(self.root, self.runner(2, 'error'), self.recorder(),
                                  probe=bad_video, stop_grace=1)
        status = json.loads((self.root / 'status.json').read_text())
        self.assertEqual(result, 2)
        self.assertIn('Runner exit 2', status['error'])
        self.assertIn('no frames', status['video_error'])
        self.assertEqual(status['runner_result']['verdict'], 'error')

    def test_missing_result_preserves_runner_exit_when_video_also_fails(self):
        runner = self.command('bad-profile.py', 'raise SystemExit(2)')
        def bad_video(path):
            raise RuntimeError('unreadable MP4')
        module.supervise(self.root, runner, self.recorder(), probe=bad_video, stop_grace=1)
        status = json.loads((self.root / 'status.json').read_text())
        self.assertIn('Runner exit 2', status['runner_error'])
        self.assertIn('runner.log', status['runner_error'])
        self.assertIn('unreadable MP4', status['video_error'])


if __name__ == '__main__':
    unittest.main()
