#!/usr/bin/env python3
"""Verify two downloaded recording bundles and prepare reviewable A/B evidence.

Requires PyYAML, but not ROS. Videos and bag data remain outside Git. Archive
contents are treated as data; no archived scripts are executed.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tarfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'driveguard_scenario_runner'))
from driveguard_scenario_runner.compare import (SIM_PIN_KEYS, build_comparison, load_run,
                                               render_markdown, configuration_description)

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_TOTAL_BYTES = 200 * 1024 * 1024
RECORDING_FILES = ('status.json', 'request.json', 'requested-scenario.yaml',
                   'runner.log', 'camera.log', 'window.log', 'rosbag.log',
                   'events.json', 'rosbag/metadata.yaml')
ARCHIVED_HELPERS = ('recorded_run.py', 'camera-recorder.py')
BUILD_NAMES = {
    'c2005594240cc60d7e143f4ddbbb5d266a8ee019': 'autoware-snapshot-c200559',
    '5b27e88e84683deb4afaf0aa917f80082a608871': 'autoware-1.8.0',
}


def build_name(result):
    commit = result['stack']['autoware_commit']
    for full_commit, name in BUILD_NAMES.items():
        if len(commit) >= 7 and full_commit.startswith(commit):
            return name
    if not re.fullmatch('[0-9a-f]{7,40}', commit):
        raise ValueError('A source commit is required for a descriptive evidence directory')
    return f'autoware-snapshot-{commit[:12]}'


def evidence_root(output, provenance):
    relative = provenance.get('evidence_root')
    if relative is None:
        return output  # Read comparisons produced before the shared evidence layout.
    if relative not in ('../run-evidence', '../../run-evidence'):
        raise ValueError('Unexpected shared evidence root')
    target = output / relative
    if target.is_symlink():
        raise ValueError('Shared evidence root cannot be a symlink')
    return target.resolve()


def evidence_path(root, relative):
    target = root / safe_member(relative)
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError('Evidence path escapes its root')
    return target


def run_path(root, source, side):
    return evidence_path(root, source.get('run_dir', f'runs/{side}/{source["run_id"]}'))


def recording_path(root, source, side):
    return evidence_path(root, source.get('recording_dir', f'recording/{side}'))


def verify_sources(root, sources):
    for source in sources.values():
        for item in source['files']:
            if sha256(evidence_path(root, item['file'])) != item['sha256']:
                raise ValueError(f'Retained evidence changed: {item["file"]}')


def verify_comparison(output):
    """Check retained bytes, report paths and scores against the original results."""
    output = output.resolve()
    provenance = read_json(output / 'provenance.json')
    sources = provenance['sources']
    root = evidence_root(output, provenance)
    verify_sources(root, sources)
    runs = [load_run(run_path(root, sources[side], side)) for side in ('a', 'b')]
    expected = build_comparison(*runs)
    recorded = read_json(output / 'comparison.json')
    if recorded['metrics'] != expected['metrics'] or recorded['comparable'] != expected['comparable']:
        raise ValueError('Comparison scores differ from retained run results')
    for side in ('a', 'b'):
        if (output / recorded['runs'][side]['dir']).resolve() != run_path(root, sources[side], side).resolve():
            raise ValueError('Comparison run path differs from provenance')
        for key in ('run_id', 'stack', 'verdict', 'reason', 'valid'):
            if recorded['runs'][side][key] != expected['runs'][side][key]:
                raise ValueError(f'Comparison run metadata differs: {side}/{key}')
    return sum(len(source['files']) for source in sources.values())


def write_report(path, text):
    # The containing directory is staged and published atomically. Normal file
    # creation preserves inherited Windows repository access; mkstemp's private
    # ACL would otherwise survive the final rename and obstruct Git/tooling.
    with path.open('w', encoding='utf-8', newline='\n') as stream:
        stream.write(text)


@contextmanager
def staging_directory(parent):
    directory = parent / f'.comparison-{uuid.uuid4().hex}'
    directory.mkdir()
    try:
        yield directory
    finally:
        if directory.resolve().parent != parent.resolve():
            raise RuntimeError('Refusing cleanup outside the requested output parent')
        shutil.rmtree(directory)


def sha256(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def safe_member(name):
    path = PurePosixPath(name)
    if path.is_absolute() or '\\' in name or '..' in path.parts or any(':' in p for p in path.parts):
        raise ValueError(f'Unsafe archive member: {name}')
    return path


def prepare_run(archive_path, side, staging, case):
    archive_path = archive_path.resolve()
    download = read_json(archive_path.parent / 'download-manifest.json')
    actual_hash = sha256(archive_path)
    if download.get('sha256') != actual_hash or download.get('bytes') != archive_path.stat().st_size:
        raise ValueError(f'{side}: archive checksum/size does not match download manifest')
    if (download.get('status') or {}).get('state') != 'complete':
        raise ValueError(f'{side}: downloaded recording is not complete')
    extracted = []
    archived_helpers = []
    total = 0
    with tarfile.open(archive_path, 'r:*') as bundle:
        members = {}
        for member in bundle:
            path = safe_member(member.name)
            if member.issym() or member.islnk():
                raise ValueError(f'{side}: archive links are not accepted: {member.name}')
            if member.isfile():
                key = path.as_posix()
                if key in members:
                    raise ValueError(f'{side}: duplicate archive member: {key}')
                members[key] = member
        candidates = [PurePosixPath(name) for name in members
                      if len(PurePosixPath(name).parts) == 4 and
                      PurePosixPath(name).parts[1] == 'results' and
                      PurePosixPath(name).name == 'result.json']
        if len(candidates) != 1:
            raise ValueError(f'{side}: expected exactly one scored run, found {len(candidates)}')
        wrapper_id, _, run_id, _ = candidates[0].parts
        run_relative = Path('runs') / side / run_id
        recording_relative = Path('recording') / side

        def copy_member(source, destination, required=False):
            nonlocal total
            item = members.get(source)
            if item is None:
                if required:
                    raise ValueError(f'{side}: required evidence missing: {source}')
                return
            if item.size <= 0 and required:
                raise ValueError(f'{side}: required evidence is empty: {source}')
            total += item.size
            if item.size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                raise ValueError(f'{side}: evidence exceeds extraction limit; review oversized logs')
            stream = bundle.extractfile(item)
            if stream is None:
                raise ValueError(f'{side}: cannot read {source}')
            data = stream.read(MAX_FILE_BYTES + 1)
            if len(data) != item.size:
                raise ValueError(f'{side}: archive member has unexpected size')
            target = staging / destination
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            extracted.append({'member': source, 'file': destination.as_posix(),
                              'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})

        for relative in ('result.json', 'scenario.yaml', 'logs/awsim.log', 'logs/autoware.log'):
            copy_member(f'{wrapper_id}/results/{run_id}/{relative}', run_relative / relative, True)
        for relative in RECORDING_FILES:
            copy_member(f'{wrapper_id}/{relative}', recording_relative / relative,
                        relative in ('status.json', 'request.json', 'runner.log', 'requested-scenario.yaml'))
        for relative in ARCHIVED_HELPERS:
            name = f'{wrapper_id}/{relative}'
            item = members.get(name)
            if item is not None:
                if item.size > MAX_FILE_BYTES:
                    raise ValueError('Archived recording helper exceeds size limit')
                data = bundle.extractfile(item).read(MAX_FILE_BYTES + 1)
                if len(data) != item.size:
                    raise ValueError('Archived recording helper has unexpected size')
                archived_helpers.append({'member': name, 'bytes': len(data),
                                         'sha256': hashlib.sha256(data).hexdigest()})
        for source in members:
            path = PurePosixPath(source)
            if (len(path.parts) == 4 and path.parts[:2] == (wrapper_id, 'clips')
                    and path.name == 'manifest.json'):
                copy_member(source, recording_relative / 'clips' / path.parts[2] / path.name)
        copy_member(f'{wrapper_id}.supervisor.log', recording_relative / 'supervisor.log')

    loaded = load_run(staging / run_relative)
    result = loaded['result']
    request = read_json(staging / recording_relative / 'request.json')
    status = read_json(staging / recording_relative / 'status.json')
    expected = f'autoware-{side}'
    if result.get('run_id') != run_id:
        raise ValueError(f'{side}: result run ID differs from directory')
    if result.get('mode') != 'launch' or result.get('verdict') in (None, 'error', 'aborted', 'no_sim_data'):
        raise ValueError(f'{side}: require a valid scored launch-mode run')
    stack = result.get('stack') or {}
    if stack.get('name') != expected or stack.get('commit_match') is not True:
        raise ValueError(f'{side}: stack identity/commit verification is missing or incorrect')
    if request.get('stack_config') != expected or status.get('state') != 'complete':
        raise ValueError(f'{side}: recording metadata disagrees with selected run')
    if status.get('runner_result') != result:
        raise ValueError(f'{side}: status runner_result differs from result.json')
    pins = (result.get('versions') or {}).get('pins') or {}
    if any(not pins.get(key) for key in SIM_PIN_KEYS):
        raise ValueError(f'{side}: simulator/map identity is incomplete')
    revision = request.get('driveguard_commit', '')
    short_revision = (result.get('versions') or {}).get('driveguard', '')
    if not re.fullmatch('[0-9a-f]{40}', revision) or not short_revision or not revision.startswith(short_revision):
        raise ValueError(f'{side}: runner revision metadata is inconsistent')
    if bool(result.get('fault')) != (case == 'lidar'):
        raise ValueError(f'{side}: run fault does not match requested {case} comparison')
    if case == 'lidar' and ((result['fault'].get('type') != 'lidar_dropout') or not result.get('fault_score')):
        raise ValueError(f'{side}: require LiDAR dropout evidence and a fault_score')
    # Portable paths in committed reports, independent of the staging directory.
    loaded['dir'] = run_relative.as_posix()
    return loaded, request, {'wrapper_run_id': wrapper_id, 'run_id': run_id,
                            'archive_name': archive_path.name, 'archive_sha256': actual_hash,
                            'archive_bytes': archive_path.stat().st_size,
                            'runner_commit': revision, 'files': extracted,
                            'archived_helpers': archived_helpers}


def publish_source(original_root, shared_root, side, source, case):
    """Publish one complete run atomically, reusing only byte-identical evidence."""
    verify_sources(original_root, {side: source})
    result = read_json(run_path(original_root, source, side) / 'result.json')
    relative = Path(build_name(result)) / ('lidar-dropout' if case == 'lidar' else 'baseline') / source['run_id']
    destination = shared_root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    updated = dict(source, run_dir=relative.as_posix(),
                   recording_dir=(relative / 'recording-metadata').as_posix(), files=[],
                   archived_helpers=list(source.get('archived_helpers', [])))
    old_run = run_path(original_root, source, side)
    old_recording = recording_path(original_root, source, side)
    with staging_directory(destination.parent) as temporary:
        staged = temporary / 'run'
        staged.mkdir()
        for item in source['files']:
            original = evidence_path(original_root, item['file'])
            if original.is_relative_to(old_recording):
                local = Path('recording-metadata') / original.relative_to(old_recording)
                if original.name in ARCHIVED_HELPERS:
                    updated['archived_helpers'].append({k: v for k, v in item.items() if k != 'file'})
                    continue
            else:
                local = original.relative_to(old_run)
            target = staged / local
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, target)
            updated['files'].append(dict(item, file=(relative / local).as_posix()))
        if not destination.exists():
            try:
                staged.rename(destination)
            except OSError:
                if not destination.exists():
                    raise
        # A concurrent publisher or a retry must contain the exact same run.
        verify_sources(shared_root, {side: updated})
        actual_files = {p.relative_to(shared_root).as_posix() for p in destination.rglob('*') if p.is_file()}
        if actual_files != {item['file'] for item in updated['files']}:
            raise ValueError(f'Existing shared run has different contents: {destination}')
    return updated


def startup_phases(path):
    stamps = {}
    previous = None
    days = 0
    for line in path.read_text(errors='replace').splitlines():
        match = re.match(r'^\[(\d\d):(\d\d):(\d\d)\] (.*)', line)
        if not match:
            continue
        h, m, s = map(int, match.groups()[:3])
        value = days + h * 3600 + m * 60 + s
        if previous is not None and value < previous:
            days += 86400
            value += 86400
        previous = value
        stamps.setdefault(match[4], value)
    def difference(end, start):
        return stamps[end] - stamps[start] if end in stamps and start in stamps else None
    return {'startup_to_engagement_wall_s': difference('Engaged, driving', 'Starting AWSIM'),
            'traffic_light_wait_wall_s': difference('Traffic-light output ready', 'Route set'),
            'driving_wall_s': difference('Shutting down Autoware and AWSIM', 'Engaged, driving')}


def write_review(staging, case, a, b, requests, provenance, root=None):
    root = root or staging
    results = [a['result'], b['result']]
    configurations = {
        side: configuration_description({'autoware_commit': result['stack']['autoware_commit'],
                                         'full': result['stack']})
        for side, result in zip(('a', 'b'), results)
    }
    labels = {side: build_name(result) for side, result in zip(('a', 'b'), results)}
    patches = [set(r['versions'].get('autoware_patches', [])) for r in results]
    keys = ('fps', 'window_video', 'window_fps', 'window_crf', 'window_width',
            'rosbag', 'bag_topics', 'bag_compression')
    differences = {key: {'a': requests[0].get(key), 'b': requests[1].get(key)}
                   for key in keys if requests[0].get(key) != requests[1].get(key)}
    summaries = {}
    for side, result in zip(('a', 'b'), results):
        events = (result.get('diagnostics') or {}).get('mrm_events', [])
        summaries[side] = {'mrm_state_transitions': len(events),
                           'transition_destination_states': dict(Counter(str(e['state']) for e in events)),
                           **startup_phases(recording_path(root, provenance[side], side) / 'runner.log')}
    observations = {'case': case, 'configurations': configurations, 'recording_setting_differences': differences,
                    'patches_only_a': sorted(patches[0] - patches[1]),
                    'patches_only_b': sorted(patches[1] - patches[0]), 'runs': summaries}
    if case == 'lidar':
        fault_checks = {}
        for side, result in zip(('a', 'b'), results):
            fault, score = result['fault'], result['fault_score']
            window = fault.get('window_sim_s') or []
            drops = fault.get('dropped_sim_s') or []
            log = (recording_path(root, provenance[side], side) / 'runner.log').read_text(errors='replace')
            valid_window = len(window) == 2 and len(drops) == 2 and window[0] <= drops[0] <= drops[1] < window[1]
            stop, distance = score.get('time_to_stop_s'), score.get('distance_after_fault_m')
            fault_checks[side] = {
                'dropped_messages': fault.get('dropped'), 'forwarded_messages_total': fault.get('forwarded'),
                'reported_drop_stamps_within_planned_window': valid_window,
                'reported_dropped_stamp_span_s': round(drops[1] - drops[0], 6) if valid_window else None,
                'relay_end_logged': 'lidar_dropout ended' in log,
                'time_to_stop_s': stop, 'distance_after_fault_m': distance,
                'within_reported_stop_threshold': isinstance(stop, (int, float)) and 0 <= stop <= score['max_time_to_stop_s'],
                'near_instant_stop_needs_context': isinstance(stop, (int, float)) and 0 <= stop <= .1
                    and isinstance(distance, (int, float)) and 0 <= distance <= .1,
            }
        observations['fault_checks'] = fault_checks
        audits = {}
        audit_links = {}
        for side in ('a', 'b'):
            path = staging / 'velocity-audits' / build_name(results[0 if side == 'a' else 1]) / 'summary.json'
            if not path.is_file():
                path = staging / f'velocity-audit-{side}' / 'summary.json'
            if path.is_file():
                audit = read_json(path)
                if audit.get('archive_sha256') != provenance[side]['archive_sha256'] or audit.get('run_id') != provenance[side]['run_id']:
                    raise ValueError('Velocity audit does not match selected comparison evidence')
                audits[side] = audit
                audit_links[side] = path.parent.relative_to(staging).as_posix() + '/review.md'
        if audits:
            observations['velocity_audits'] = audits
            observations['stop_latency_comparison_inconclusive'] = any(
                audit['already_below_threshold_pre_fault_1s'] for audit in audits.values())
    write_report(staging / 'review.json', json.dumps(observations, indent=2) + '\n')
    lines = [f'# {case.title()} evidence review', '',
             'See [comparison.md](comparison.md) for the generated scorecard and '
             '[provenance.json](provenance.json) for archive and extracted-file checksums.', '',
             'Both inputs are valid scored launch-mode runs, with verified profile identities. '
             'The comparison engine checks semantic scenario equality, simulator/map pins, '
             'fault configuration, and distinct stack identities.', '',
             '## Software under test', '',
             f'- **{labels["a"]}:** {configurations["a"]["role"]}. '
             f'{configurations["a"]["release"]}; top-level commit `{configurations["a"]["commit"]}`.',
             f'- **{labels["b"]}:** {configurations["b"]["role"]}. '
             f'{configurations["b"]["release"]}; top-level commit `{configurations["b"]["commit"]}`.',
             'The scorecard lists declared Core, Universe, and Launch lockfile refs. '
             'These describe two source configurations of the same Autoware stack; '
             'the run verifies top-level identity, not every installed component or manual edit.', '',
             '## Additional observations', '',
             f'| Observation | {labels["a"]} | {labels["b"]} |', '| --- | --- | --- |']
    for key, label in (('mrm_state_transitions', 'Recorded MRM state transitions'),
                       ('startup_to_engagement_wall_s', 'Startup to engagement, wall seconds'),
                       ('traffic_light_wait_wall_s', 'Traffic-light readiness wait, wall seconds'),
                       ('driving_wall_s', 'Driving interval, wall seconds')):
        lines.append(f'| {label} | {summaries["a"][key]} | {summaries["b"][key]} |')
    lines += ['', 'MRM transitions include startup and recovery states; these counts are not counts '
              'of distinct safety incidents. They require review alongside the event timelines, '
              'bag, and logs. A passing verdict does not imply no MRM activity.', '',
              '## Recorded differences and limits', '',
              '- Traffic is unseeded. One pair does not establish a performance ranking or statistical significance.',
              '- Startup includes model compilation and cache effects; do not interpret it as steady-state driving performance.',
              '- Recording settings are checked separately below; the comparison engine does not enforce them.',
              f'- Recording-setting differences: `{json.dumps(differences, sort_keys=True)}`.',
              f'- Reported patch inventory only in A: `{json.dumps(observations["patches_only_a"])}`.',
              f'- Reported patch inventory only in B: `{json.dumps(observations["patches_only_b"])}`.',
              '- These inventories are metadata, not a diff of applied runtime files. Manually applied '
              'patches may be absent; retain operator context rather than rewriting original results.',
              '- The LiDAR remap defaults to raw input without an override in baseline mode. '
              'Fault-mode wiring and actual suppression must be assessed from the fault evidence.',
              '- Helper implementation/timestamp instrumentation may differ between recording sessions; '
              'original request metadata is retained with each shared run. Executed helper '
              'snapshots remain in the source archives and their hashes are listed in provenance.',
              '- Videos and bags remain in the external source archives, identified by SHA-256. '
              'No video or bag data is committed here.']
    if case == 'lidar':
        lines += ['', '## LiDAR fault observations', '',
                  f'| Observation | {labels["a"]} | {labels["b"]} |', '| --- | --- | --- |']
        for key, label in (('dropped_messages', 'Reported dropped scans'),
                           ('reported_drop_stamps_within_planned_window', 'Drop stamps within scheduled window'),
                           ('reported_dropped_stamp_span_s', 'First-to-last dropped scan stamp span, s'),
                           ('relay_end_logged', 'Relay end logged'),
                           ('time_to_stop_s', 'Scored time to stop, s'),
                           ('distance_after_fault_m', 'Scored distance after fault, m'),
                           ('near_instant_stop_needs_context', 'Near-instant stop flag')):
            lines.append(f'| {label} | {fault_checks["a"][key]} | {fault_checks["b"][key]} |')
        lines += ['', 'Counters and scan timestamps report actual suppression; the relay end log '
                  'indicates it saw post-window data. Total forwarding is a whole-run count, '
                  'not a post-fault rate measurement. These default bags omit raw/relayed LiDAR.', '',
                  'A near-zero stop time and distance can occur if the vehicle was already stopped '
                  'or moving very slowly. It does not demonstrate braking from motion or faster '
                  'fault detection. Inspect pre-fault velocity/video before making that claim. '
                  'The configured 10-second stopping threshold is provisional, not a validated safety limit.']
        if audits:
            lines += ['', '## Offline pre-fault velocity review', '',
                      'The original archive hashes were verified, bags decompressed to disposable local '
                      'copies, and velocity samples decoded using their Header simulation timestamps '
                      '(the same clock as fault scoring). No live recorder database was queried.', '']
            for side, audit in audits.items():
                sample = audit['last_pre_fault_sample']
                lines.append(f'- {labels[side]}: {audit["conclusion"]} Latest pre-fault speed '
                             f'{sample["speed_mps"]:.6f} m/s at {sample["relative_s"]:.6f} s; '
                             f'[full review and samples]({audit_links[side]}).')
            if observations['stop_latency_comparison_inconclusive']:
                lines += ['', '**The numerical stop-latency difference is not a like-for-like braking '
                          'comparison: a selected vehicle was already below the stop threshold before '
                          'the fault.** Preserve the scored outcomes, but do not interpret this delta '
                          'as a difference in fault-reaction capability.']
    lines += ['', '## Selected recordings', '']
    for side in ('a', 'b'):
        p = provenance[side]
        lines.append(f'- {labels[side]}: `{p["wrapper_run_id"]}` / `{p["run_id"]}`; '
                     f'source archive SHA-256 `{p["archive_sha256"]}`.')
    write_report(staging / 'review.md', '\n'.join(lines) + '\n')


def prepare(a_archive, b_archive, output, case):
    output = output.resolve()
    if output.exists():
        raise ValueError('Output already exists; choose a new directory to preserve previous evidence')
    output.parent.mkdir(parents=True, exist_ok=True)
    # Stage under the same parent for an atomic rename; failed validation leaves
    # no half-written final report. Only this tool's temporary directory is removed.
    with staging_directory(output.parent) as temporary:
        staging = temporary / 'evidence'
        staging.mkdir()
        a, request_a, source_a = prepare_run(a_archive, 'a', staging, case)
        b, request_b, source_b = prepare_run(b_archive, 'b', staging, case)
        comparison = build_comparison(a, b)
        if not comparison['comparable'] or not all(r['valid'] for r in comparison['runs'].values()) or not comparison['metrics']:
            raise ValueError('Comparison is blocked or invalid: ' + json.dumps(comparison['findings']))
        shared = output.parent / 'run-evidence'
        sources = {
            side: publish_source(staging, shared, side, source, case)
            for side, source in (('a', source_a), ('b', source_b))
        }
        for side in ('a', 'b'):
            comparison['runs'][side]['dir'] = '../run-evidence/' + sources[side]['run_dir']
        write_report(staging / 'comparison.json', json.dumps(comparison, indent=2) + '\n')
        write_report(staging / 'comparison.md', render_markdown(comparison))
        write_report(staging / 'provenance.json', json.dumps({
            'prepared_at_utc': datetime.now(timezone.utc).isoformat(),
            'schema_version': 2, 'evidence_root': '../run-evidence',
            'case': case, 'sources': sources}, indent=2) + '\n')
        write_review(staging, case, a, b, (request_a, request_b), sources, shared)
        # Only reports are published here. Run evidence has its own atomic publication.
        shutil.rmtree(staging / 'runs')
        shutil.rmtree(staging / 'recording')
        staging.rename(output)
    return comparison


def refresh_review(output):
    """Regenerate supplemental notes after verifying the retained source files."""
    output = output.resolve()
    provenance = read_json(output / 'provenance.json')
    sources = provenance['sources']
    root = evidence_root(output, provenance)
    verify_sources(root, sources)
    loaded, requests = [], []
    for side in ('a', 'b'):
        loaded.append(load_run(run_path(root, sources[side], side)))
        requests.append(read_json(recording_path(root, sources[side], side) / 'request.json'))
    write_review(output, provenance['case'], *loaded, requests, sources, root)


def migrate_legacy(legacy, output):
    """Copy historical reports into the shared layout, verifying every source hash."""
    legacy, output = legacy.resolve(), output.resolve()
    if output.exists():
        raise ValueError('Output already exists; migration requires a fresh destination')
    names = {'baseline-20261116-patched': 'baseline', 'lidar-20261116': 'lidar-dropout',
             'baseline-20261116': 'historical/baseline-before-lidar-patch'}
    with staging_directory(output.parent) as temporary:
        destination = temporary / 'comparison-results'
        destination.mkdir()
        for name in ('README.md', 'operator-notes.md'):
            shutil.copyfile(legacy / name, destination / name)
        for old_name, new_name in names.items():
            original = legacy / old_name
            verify_comparison(original)
            report = destination / new_name
            report.mkdir(parents=True)
            provenance = read_json(original / 'provenance.json')
            shared = destination / 'run-evidence'
            sources = {side: publish_source(original, shared, side, provenance['sources'][side], provenance['case'])
                       for side in ('a', 'b')}
            relative_root = Path(os.path.relpath(shared, report)).as_posix()
            provenance.update(schema_version=2, evidence_root=relative_root, sources=sources)
            write_report(report / 'provenance.json', json.dumps(provenance, indent=2) + '\n')
            comparison = read_json(original / 'comparison.json')
            for side in ('a', 'b'):
                comparison['runs'][side]['dir'] = relative_root + '/' + sources[side]['run_dir']
                old_audit = original / f'velocity-audit-{side}'
                if old_audit.is_dir():
                    audit = report / 'velocity-audits' / build_name(comparison['runs'][side])
                    audit.mkdir(parents=True)
                    for filename in ('review.md', 'summary.json', 'samples.csv'):
                        shutil.copyfile(old_audit / filename, audit / filename)
            write_report(report / 'comparison.json', json.dumps(comparison, indent=2) + '\n')
            refresh_scorecard(report)
            refresh_review(report)
            verify_comparison(report)
        destination.rename(output)


def refresh_scorecard(output):
    """Refresh formatting only; keep recorded JSON values and timestamps."""
    output = output.resolve()
    comparison = read_json(output / 'comparison.json')
    write_report(output / 'comparison.md', render_markdown(comparison))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--a-archive', type=Path)
    parser.add_argument('--b-archive', type=Path)
    parser.add_argument('--case', choices=('baseline', 'lidar'))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--migrate-legacy-root', type=Path,
                        help='Copy legacy comparison results to a fresh shared-evidence layout')
    modes.add_argument('--verify', action='store_true', help='Verify source hashes, run paths and recorded scores')
    modes.add_argument('--refresh-review', action='store_true', help='Verify retained evidence and regenerate review notes only')
    modes.add_argument('--refresh-scorecard', action='store_true', help='Refresh Markdown formatting from unchanged comparison.json')
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    if not (args.refresh_review or args.refresh_scorecard or args.migrate_legacy_root or args.verify) and not all((args.a_archive, args.b_archive, args.case)):
        parser.error('New comparisons require both archives and --case')
    try:
        if args.verify:
            count = verify_comparison(args.output_dir)
            print(f'Verified {count} retained evidence references and recorded scores: {args.output_dir}')
            return 0
        if args.migrate_legacy_root:
            migrate_legacy(args.migrate_legacy_root, args.output_dir)
            print(f'Comparison evidence migrated: {args.output_dir}')
            return 0
        if args.refresh_scorecard:
            refresh_scorecard(args.output_dir)
            print(f'Scorecard formatting refreshed; JSON unchanged: {args.output_dir}')
            return 0
        if args.refresh_review:
            refresh_review(args.output_dir)
            print(f'Review refreshed; original evidence and scorecard unchanged: {args.output_dir}')
            return 0
        result = prepare(args.a_archive, args.b_archive, args.output_dir, args.case)
    except (OSError, ValueError, tarfile.TarError) as exc:
        parser.exit(2, f'Comparison preparation failed: {exc}\n')
    print(f'Comparable: {result["comparable"]}; report: {args.output_dir / "comparison.md"}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
