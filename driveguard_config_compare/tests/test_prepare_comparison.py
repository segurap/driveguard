"""Archive verification/extraction tests; requires PyYAML, no ROS or GPU."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('prepare_comparison', Path(__file__).resolve().parents[1] / 'prepare_comparison.py')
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
                  'stack': {'name': f'autoware-{side}', 'autoware_commit': ('c2005594240cc60d7e143f4ddbbb5d266a8ee019' if side == 'a' else '5b27e88e84683deb4afaf0aa917f80082a608871'), 'commit_match': True},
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
        self.assertGreater(module.verify_comparison(output), 0)
        self.assertIn('Difference (B - A)', (output/'comparison.md').read_text())
        original_json = module.sha256(output/'comparison.json')
        module.refresh_scorecard(output)
        self.assertEqual(module.sha256(output/'comparison.json'), original_json)
        self.assertEqual(result['runs']['a']['dir'], '../run-evidence/autoware-snapshot-c200559/baseline/run-a')
        self.assertEqual((self.root/'run-evidence/autoware-snapshot-c200559/baseline/run-a/logs/awsim.log').read_bytes(), b'simulator log\n')
        self.assertFalse(list(output.rglob('*.mp4')))
        self.assertFalse(list(output.rglob('*.db3')))
        self.assertFalse(list(self.root.rglob('recorded_run.py')))
        self.assertTrue(module.read_json(output/'provenance.json')['sources']['a']['archived_helpers'])
        provenance = module.read_json(output/'provenance.json')
        for side in ('a','b'):
            for item in provenance['sources'][side]['files']:
                self.assertEqual(module.sha256(module.evidence_root(output, provenance)/item['file']), item['sha256'])
        original_scorecard = module.sha256(output/'comparison.md')
        module.refresh_review(output)
        self.assertEqual(module.sha256(output/'comparison.md'), original_scorecard)
        (self.root/'run-evidence/autoware-snapshot-c200559/baseline/run-a/logs/awsim.log').write_text('changed')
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

    def test_shared_evidence_is_reused_and_changed_evidence_is_rejected(self):
        a, b = self.archive('a'), self.archive('b')
        module.prepare(a, b, self.root/'first', 'baseline')
        module.prepare(a, b, self.root/'second', 'baseline')
        results = list((self.root/'run-evidence').rglob('result.json'))
        self.assertEqual(len(results), 2)
        results[0].write_text('changed')
        with self.assertRaisesRegex(ValueError, 'Retained evidence changed'):
            module.prepare(a, b, self.root/'third', 'baseline')
        self.assertFalse((self.root/'third').exists())

    def test_shared_root_and_source_paths_cannot_escape(self):
        with self.assertRaisesRegex(ValueError, 'Unexpected shared evidence root'):
            module.evidence_root(self.root/'comparison', {'evidence_root':'../../../outside'})
        with self.assertRaisesRegex(ValueError, 'Unsafe archive member'):
            module.evidence_path(self.root, '../outside')

    def test_verifier_rejects_changed_report_scores(self):
        output = self.root/'comparison'
        module.prepare(self.archive('a'), self.archive('b'), output, 'baseline')
        comparison = module.read_json(output/'comparison.json')
        comparison['metrics'][0]['b_minus_a'] = 999
        module.write_report(output/'comparison.json', json.dumps(comparison))
        with self.assertRaisesRegex(ValueError, 'scores differ'):
            module.verify_comparison(output)

    def test_legacy_self_contained_evidence_can_still_be_reviewed(self):
        output = self.root/'legacy'
        output.mkdir()
        sources = {}
        for side in ('a', 'b'):
            _, _, sources[side] = module.prepare_run(self.archive(side), side, output, 'baseline')
        module.write_report(output/'provenance.json', json.dumps({'case':'baseline', 'sources':sources}))
        module.refresh_review(output)
        self.assertTrue((output/'review.md').is_file())

    def test_migration_reuses_runs_and_preserves_scores(self):
        legacy = self.root/'legacy'
        legacy.mkdir()
        for name in ('README.md', 'operator-notes.md'):
            (legacy/name).write_text('Fixture notes\n')
        archives = {side:self.archive(side) for side in ('a', 'b')}
        for name in ('baseline-20261116', 'baseline-20261116-patched', 'lidar-20261116'):
            folder = legacy/name
            folder.mkdir()
            runs, sources = [], {}
            for side in ('a', 'b'):
                run, _, sources[side] = module.prepare_run(archives[side], side, folder, 'baseline')
                runs.append(run)
            module.write_report(folder/'provenance.json', json.dumps({'case':'baseline','sources':sources}))
            module.write_report(folder/'comparison.json', json.dumps(module.build_comparison(*runs)))
        output = self.root/'migrated'
        module.migrate_legacy(legacy, output)
        self.assertEqual(len(list((output/'run-evidence').rglob('result.json'))), 2)
        for report in output.rglob('comparison.json'):
            self.assertGreater(module.verify_comparison(report.parent), 0)
        self.assertTrue((legacy/'baseline-20261116/comparison.json').is_file())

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

    def test_run_without_sim_data_is_not_accepted(self):
        a, b = self.archive('a'), self.archive('b',verdict='no_sim_data')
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
