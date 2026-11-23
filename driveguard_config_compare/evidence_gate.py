"""Validate the comparison collection through the CI gate's run validator."""
from pathlib import Path

from .prepare_comparison import evidence_root, read_json, sha256, verify_comparison
from driveguard_scenario_runner.compare import ComparisonError


HISTORICAL_RUN_ID = '20261116-023108_shinjuku_spawn_to_lanelet136'
HISTORICAL_RUN = Path('run-evidence/autoware-snapshot-c200559/baseline') / HISTORICAL_RUN_ID
HISTORICAL_REPORT = Path('historical/baseline-before-lidar-patch')
HISTORICAL_LOG_SHA256 = 'd12b7206a9aeb4e8fcaf7959890f5478c0db7b5ab079a05f7c3d391bbe488d62'
HISTORICAL_CRASH = (
    'Crash during active drive: autoware.log:1255: Unhandled C++ exception -> '
    "[autoware_pose_instability_detector_node-30] terminate called after throwing an instance of 'std::runtime_error'"
)


def is_retained_setup_crash(run, relative_run, message):
    if relative_run != HISTORICAL_RUN or message != HISTORICAL_CRASH:
        return False
    try:
        return sha256(run / 'logs/autoware.log') == HISTORICAL_LOG_SHA256
    except OSError:
        return False


def verify_collection(collection, verify_run_directory, strict_timestamps=False):
    """Check every nested run, then verify report references, hashes and scores.

    The caller supplies the same run validator used for ordinary results, so
    nested runs receive the CI gate's schema, log and timestamp checks too.
    """
    collection = Path(collection).resolve()
    errors, warnings = [], []
    info = {'run_id': collection.name, 'path': str(collection),
            'scenario': 'Configuration comparison collection', 'mode': 'launch',
            'verdict': 'See individual run results', 'runs_checked': 0, 'reports_checked': 0}
    shared = collection / 'run-evidence'
    if not shared.is_dir() or shared.is_symlink():
        return [f'Missing or unsafe shared run-evidence directory: {shared}'], warnings, info

    # The documented layout is build/scenario/original-run-id. Enumerate the
    # directories, including incomplete runs whose result.json has disappeared.
    runs = sorted(path for path in shared.glob('*/*/*') if path.is_dir())
    if not runs:
        errors.append('Comparison collection contains no run evidence')
    for run in runs:
        if not run.resolve().is_relative_to(shared.resolve()):
            errors.append(f'Run evidence escapes the collection: {run}')
            continue
        run_errors, run_warnings, _ = verify_run_directory(run, strict_timestamps=strict_timestamps)
        relative_run = run.relative_to(collection)
        retained_finding = False
        for message in run_errors:
            if not retained_finding and is_retained_setup_crash(run, relative_run, message):
                warnings.append(f'{relative_run}: Retained historical setup crash (excluded from '
                                f'passing qualification evidence). Original finding: {message}')
                retained_finding = True
            else:
                errors.append(f'{relative_run}: {message}')
        warnings.extend(f'{relative_run}: {message}' for message in run_warnings)
        info['runs_checked'] += 1
    # Do not silently ignore run artifacts placed at an unexpected depth.
    expected = set(runs)
    for marker in ('result.json', 'scenario.yaml'):
        for path in shared.rglob(marker):
            if 'recording-metadata' not in path.parts and path.parent not in expected:
                errors.append(f'Run artifact outside build/scenario/run layout: {path}')

    reports = {path.parent for marker in ('comparison.json', 'comparison.md', 'provenance.json', 'review.json')
               for path in collection.rglob(marker) if not path.is_relative_to(shared)}
    if not reports:
        errors.append('Comparison collection contains no comparison reports')
    for report in sorted(reports):
        missing = [name for name in ('comparison.json', 'comparison.md', 'provenance.json',
                                     'review.json', 'review.md')
                   if not (report / name).is_file() or (report / name).stat().st_size == 0]
        if missing:
            errors.append(f'{report.relative_to(collection)}: missing or empty reports: {", ".join(missing)}')
            continue
        try:
            provenance = read_json(report / 'provenance.json')
            if report.relative_to(collection) != HISTORICAL_REPORT and any(
                source['run_id'] == HISTORICAL_RUN_ID for source in provenance['sources'].values()
            ):
                raise ValueError('Report references the historical run excluded from qualification')
            if evidence_root(report, provenance) != shared.resolve():
                raise ValueError('Report must reference this collection\'s shared run evidence')
            verify_comparison(report)
            review = read_json(report / 'review.json')
            if review.get('case') != provenance['case']:
                raise ValueError('Review scenario differs from provenance')
            for audit in (report / 'velocity-audits').glob('*'):
                for name in ('summary.json', 'samples.csv', 'review.md'):
                    if not (audit / name).is_file() or (audit / name).stat().st_size == 0:
                        raise ValueError(f'Missing or empty velocity audit artifact: {audit / name}')
                summary = read_json(audit / 'summary.json')
                side = summary['side']
                source = provenance['sources'][side]
                if (summary['archive_sha256'] != source['archive_sha256']
                        or summary['run_id'] != source['run_id']
                        or review.get('velocity_audits', {}).get(side) != summary):
                    raise ValueError(f'Velocity audit does not match source/review: {audit}')
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ComparisonError) as exc:
            errors.append(f'{report.relative_to(collection)}: {exc}')
        info['reports_checked'] += 1
    return errors, warnings, info
