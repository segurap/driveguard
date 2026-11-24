"""Comparison collection coverage for PR #8's evidence validator adapter."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from driveguard_config_compare import evidence_gate
import test_prepare_comparison as fixtures


class EvidenceGateTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PreparationTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root / 'driveguard_config_compare'
        self.report = self.root / 'baseline'
        fixtures.module.prepare(self.fixture.archive('a'), self.fixture.archive('b'),
                                self.report, 'baseline')
        self.checked = []

    def validate_run(self, path, strict_timestamps=False):
        self.checked.append(path)
        missing = [name for name in ('result.json', 'scenario.yaml', 'logs/awsim.log', 'logs/autoware.log')
                   if not (path / name).is_file()]
        return missing, [], {}

    def verify(self):
        return evidence_gate.verify_collection(self.root, self.validate_run)

    def test_checks_every_nested_run_and_the_report(self):
        errors, _, info = self.verify()
        self.assertEqual(errors, [])
        self.assertEqual(len(self.checked), 2)
        self.assertEqual(info['runs_checked'], 2)
        self.assertEqual(info['reports_checked'], 1)

    def test_missing_nested_logs_fail(self):
        next((self.root / 'run-evidence').rglob('awsim.log')).unlink()
        errors, _, _ = self.verify()
        self.assertTrue(any('logs/awsim.log' in message or 'awsim.log' in message for message in errors))

    def test_changed_recording_metadata_fails_hash_validation(self):
        next((self.root / 'run-evidence').rglob('request.json')).write_text('{}')
        errors, _, _ = self.verify()
        self.assertTrue(any('Retained evidence changed' in message for message in errors))

    def test_incomplete_unreferenced_run_is_not_skipped(self):
        extra = self.root / 'run-evidence/autoware-1.8.0/lidar-dropout/incomplete'
        extra.mkdir(parents=True)
        errors, _, info = self.verify()
        self.assertEqual(info['runs_checked'], 3)
        self.assertTrue(any('incomplete' in message and 'result.json' in message for message in errors))

    def test_missing_report_provenance_fails(self):
        (self.report / 'provenance.json').unlink()
        errors, _, _ = self.verify()
        self.assertTrue(any('provenance.json' in message for message in errors))

    def test_changed_report_scores_fail(self):
        comparison = fixtures.module.read_json(self.report / 'comparison.json')
        comparison['metrics'][0]['b_minus_a'] = 999
        fixtures.module.write_report(self.report / 'comparison.json', fixtures.json.dumps(comparison))
        errors, _, _ = self.verify()
        self.assertTrue(any('scores differ' in message for message in errors))

    def test_crash_findings_are_not_downgraded_for_historical_runs(self):
        def crashed(path, strict_timestamps=False):
            return ['Crash during active drive'], [], {}
        errors, _, _ = evidence_gate.verify_collection(self.root, crashed)
        self.assertEqual(len(errors), 2)
        self.assertTrue(all('Crash during active drive' in message for message in errors))

    def test_only_exact_retained_crash_is_downgraded(self):
        run = (self.root / evidence_gate.HISTORICAL_RUN).resolve()
        log = run / 'logs/autoware.log'
        log.parent.mkdir(parents=True)
        log.write_bytes(b'original archived log')

        def crashed(path, strict_timestamps=False):
            if path == run:
                return [evidence_gate.HISTORICAL_CRASH, 'Another crash'], [], {}
            return [evidence_gate.HISTORICAL_CRASH], [], {}

        with patch.object(evidence_gate, 'HISTORICAL_LOG_SHA256', evidence_gate.sha256(log)):
            errors, warnings, info = evidence_gate.verify_collection(self.root, crashed)
            self.assertEqual(info['runs_checked'], 3)
            self.assertEqual(len(errors), 3)
            self.assertTrue(any('Another crash' in message for message in errors))
            self.assertEqual(len(warnings), 1)
            self.assertIn(evidence_gate.HISTORICAL_CRASH, warnings[0])

            log.write_bytes(b'changed archived log')
            errors, warnings, _ = evidence_gate.verify_collection(self.root, crashed)
            self.assertEqual(len(errors), 4)
            self.assertEqual(warnings, [])

    def test_nonhistorical_report_cannot_include_excluded_run(self):
        from json import dumps

        path = self.report / 'provenance.json'
        provenance = fixtures.module.read_json(path)
        provenance['sources']['a']['run_id'] = evidence_gate.HISTORICAL_RUN_ID
        path.write_text(dumps(provenance), encoding='utf-8')
        errors, _, _ = self.verify()
        self.assertTrue(any('historical run excluded from qualification' in message for message in errors))


if __name__ == '__main__':
    unittest.main()
