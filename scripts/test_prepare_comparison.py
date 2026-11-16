"""Archive verification/extraction tests; requires PyYAML, no ROS or GPU."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('prepare_comparison', Path(__file__).with_name('prepare_comparison.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def archive(self, side, *, verdict='pass', scenario='name: baseline\n', unsafe=False,
                fault=None, fault_score=None):
        folder = self.root / side
        folder.mkdir()
        archive = folder / 'recording-bundle.tar.gz'
        run_id = f'run-{side}'
        result = {'run_id': run_id, 'mode': 'launch', 'verdict': verdict,
                  'stack': {'name': f'autoware-{side}', 'autoware_commit': side, 'commit_match': True},
                  'versions': {'driveguard': 'a'*7, 'pins': {k:k for k in module.SIM_PIN_KEYS}},
                  'metrics': {'drive_sim_time_s': 10, 'distance_traveled_m': 20},
                  'fault': fault, 'fault_score': fault_score}
        files = {f'recorded-{side}/results/{run_id}/result.json': json.dumps(result).encode(),
                 f'recorded-{side}/results/{run_id}/scenario.yaml': scenario.encode(),
                 f'recorded-{side}/results/{run_id}/logs/awsim.log': b'simulator log\n',
                 f'recorded-{side}/results/{run_id}/logs/autoware.log': b'stack log\n',
                 f'recorded-{side}/status.json': json.dumps({'state':'complete','runner_result':result}).encode(),
                 f'recorded-{side}/request.json': json.dumps({'stack_config':f'autoware-{side}', 'driveguard_commit':'a'*40}).encode(),
                 f'recorded-{side}/requested-scenario.yaml': scenario.encode(),
                 f'recorded-{side}/runner.log': b'[00:00:00] Starting AWSIM\n[00:01:00] Engaged, driving\n',
                 f'recorded-{side}/camera/camera.mp4': b'video must not be extracted',
                 f'recorded-{side}/rosbag/data.db3': b'bag must not be extracted',
                 f'recorded-{side}/recorded_run.py': b'raise RuntimeError("Never execute archived code")\n'}
        if unsafe:
            files['../escape.txt'] = b'unsafe'
        with tarfile.open(archive, 'w:gz') as bundle:
            for name, data in files.items():
                member = tarfile.TarInfo(name)
                member.size = len(data)
                bundle.addfile(member, io.BytesIO(data))
        (folder / 'download-manifest.json').write_text(json.dumps({
            'bytes':archive.stat().st_size, 'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
            'status':{'state':'complete'}}))
        return archive

    def test_generates_portable_reports_and_exact_evidence_without_media(self):
        a, b = self.archive('a'), self.archive('b')
        output = self.root / 'comparison'
        result = module.prepare(a, b, output, 'baseline')
        self.assertTrue(result['comparable'])
        self.assertIn('Difference (B - A)', (output/'comparison.md').read_text())
        original_json = module.sha256(output/'comparison.json')
        module.refresh_scorecard(output)
        self.assertEqual(module.sha256(output/'comparison.json'), original_json)
        self.assertEqual(result['runs']['a']['dir'], 'runs/a/run-a')
        self.assertEqual((output/'runs/a/run-a/logs/awsim.log').read_bytes(), b'simulator log\n')
        self.assertFalse(list(output.rglob('*.mp4')))
        self.assertFalse(list(output.rglob('*.db3')))
        self.assertTrue((output/'recording/a/recorded_run.py').is_file())
        provenance = module.read_json(output/'provenance.json')
        for side in ('a','b'):
            for item in provenance['sources'][side]['files']:
                self.assertEqual(module.sha256(output/item['file']), item['sha256'])
        original_scorecard = module.sha256(output/'comparison.md')
        module.refresh_review(output)
        self.assertEqual(module.sha256(output/'comparison.md'), original_scorecard)
        (output/'runs/a/run-a/logs/awsim.log').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'Retained evidence changed'):
            module.refresh_review(output)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            module.prepare(a, b, output, 'baseline')

    def test_checksum_mismatch_fails_without_final_output(self):
        a, b = self.archive('a'), self.archive('b')
        with a.open('ab') as stream: stream.write(b'changed')
        output = self.root/'out'
        with self.assertRaisesRegex(ValueError, 'checksum/size'):
            module.prepare(a,b,output,'baseline')
        self.assertFalse(output.exists())

    def test_unsafe_member_fails_without_extracting_it(self):
        a, b = self.archive('a',unsafe=True), self.archive('b')
        with self.assertRaisesRegex(ValueError, 'Unsafe archive'):
            module.prepare(a,b,self.root/'out','baseline')
        self.assertFalse((self.root/'escape.txt').exists())

    def test_mismatched_scenario_is_not_published_as_comparable(self):
        a, b = self.archive('a'), self.archive('b',scenario='name: different\n')
        with self.assertRaisesRegex(ValueError, 'blocked or invalid'):
            module.prepare(a,b,self.root/'out','baseline')
        self.assertFalse((self.root/'out').exists())

    def test_aborted_run_is_not_accepted(self):
        a, b = self.archive('a'), self.archive('b',verdict='aborted')
        with self.assertRaisesRegex(ValueError, 'valid scored'):
            module.prepare(a,b,self.root/'out','baseline')

    def test_lidar_review_flags_near_instant_stop_without_changing_verdict(self):
        fault = {'type':'lidar_dropout','start_after_s':30,'duration_s':10,'max_time_to_stop_s':10,
                 'window_sim_s':[10,20],'dropped_sim_s':[10.02,19.92],'dropped':100,'forwarded':500}
        a = self.archive('a',fault=fault,fault_score={'time_to_stop_s':.02,'distance_after_fault_m':0,'max_time_to_stop_s':10})
        b = self.archive('b',fault=fault,fault_score={'time_to_stop_s':3.55,'distance_after_fault_m':11.04,'max_time_to_stop_s':10})
        output = self.root/'lidar'
        comparison = module.prepare(a,b,output,'lidar')
        review = module.read_json(output/'review.json')
        self.assertTrue(review['fault_checks']['a']['near_instant_stop_needs_context'])
        self.assertFalse(review['fault_checks']['b']['near_instant_stop_needs_context'])
        self.assertEqual(comparison['runs']['a']['verdict'], 'pass')


if __name__ == '__main__':
    unittest.main()
