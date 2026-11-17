"""Clip alignment and real FFmpeg export tests; no ROS or GPU required."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('clip_recording', Path(__file__).resolve().parents[1] / 'recording' / 'clip_recording.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ClipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'run'
        (self.root / 'results/scenario').mkdir(parents=True)
        (self.root / 'status.json').write_text('{"state":"complete"}')

    def test_legacy_log_handles_midnight(self):
        (self.root / 'results/scenario/result.json').write_text('{"started_at":"2026-11-15T23:59:50+00:00"}')
        (self.root / 'runner.log').write_text('[23:59:50] Starting AWSIM\n[00:01:00] Engaged, driving\n[00:04:00] Shutting down Autoware and AWSIM\n')
        start, end, source = module.milestones(self.root)
        self.assertEqual(end - start, 180)
        self.assertIn('one-second', source)

    def test_precise_observations_preferred(self):
        (self.root / 'events.json').write_text('{"engaged":{"unix_s":100.25},"driving_ended":{"unix_s":105.4}}')
        self.assertEqual(module.milestones(self.root), (100.25, 105.4, 'events.json'))

    def test_camera_mapping_uses_captured_frames_not_wall_clock_subtraction(self):
        path = self.root / 'timing.jsonl'
        path.write_text('\n'.join(json.dumps({'frame':i,'media_s':i/5,'captured_unix_s':t})
                                  for i,t in enumerate([100,101,150,151,152,160])))
        start, end = module.camera_range(path, 150, 152, 1, 1, 1.2, 6)
        self.assertEqual(start, .2)
        self.assertEqual(end, 1.2)

    def test_bad_sidecar_is_rejected(self):
        path = self.root / 'timing.jsonl'
        path.write_text('{"frame":0,"media_s":0,"captured_unix_s":100}\n')
        with self.assertRaisesRegex(ValueError, 'encoded frame count'):
            module.camera_range(path, 100, 101, 5, 5, 2, 10)

    def test_active_run_cannot_be_clipped(self):
        (self.root / 'status.json').write_text('{"state":"running"}')
        with self.assertRaisesRegex(ValueError, 'finalized'):
            module.make_clips(self.root)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg not installed')
    def test_real_clips_and_compact_archive_preserve_originals(self):
        (self.root / 'camera').mkdir()
        video = self.root / 'awsim-window.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc=size=64x48:rate=10',
                        '-t','6','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(video)], check=True)
        shutil.copy2(video, self.root / 'camera/camera.mp4')
        (self.root / 'window.log').write_text('Duration: N/A, start: 1000.000000, bitrate: 0\n')
        (self.root / 'events.json').write_text('{"engaged":{"unix_s":1002},"driving_ended":{"unix_s":1004}}')
        (self.root / 'camera/timing.jsonl').write_text('\n'.join(
            json.dumps({'frame':i,'media_s':i/10,'captured_unix_s':1000+i/10}) for i in range(60)))
        original_hash = module.digest(video)
        result = module.make_clips(self.root, before=1, after=1)
        manifest = json.loads(Path(result['manifest']).read_text())
        self.assertEqual(len(manifest['clips']), 2)
        self.assertEqual(module.digest(video), original_hash)
        for clip in manifest['clips']:
            self.assertAlmostEqual(clip['duration_s'], 4, delta=.2)
        with tarfile.open(result['archive']) as archive:
            names = archive.getnames()
        self.assertNotIn('run/awsim-window.mp4', names)
        self.assertNotIn('run/camera/camera.mp4', names)
        self.assertIn('run/clips/pre1-post1-crf26/window.mp4', names)
        self.assertIn('run/clips/pre1-post1-crf26/camera.mp4', names)
        self.assertIn('run/status.json', names)
        # Legacy camera is explicitly omitted when only the window can align.
        (self.root / 'camera/timing.jsonl').unlink()
        legacy = module.make_clips(self.root, before=0, after=0)
        legacy_manifest = json.loads(Path(legacy['manifest']).read_text())
        self.assertIn('camera/camera.mp4', legacy_manifest['omitted_videos'])
        video.unlink()
        with self.assertRaisesRegex(ValueError, 'Legacy camera-only'):
            module.make_clips(self.root, before=2, after=2)
        manual = module.make_clips(self.root, before=2, after=2, camera_start=1, camera_end=5)
        self.assertEqual(len(json.loads(Path(manual['manifest']).read_text())['clips']), 1)


if __name__ == '__main__':
    unittest.main()
