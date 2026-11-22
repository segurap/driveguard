#!/usr/bin/env python3
"""Review velocity around a completed LiDAR fault using an offline bag copy.

Requires PyYAML and zstandard; no ROS, Pod, or simulation required. Supports
CDR1 autoware_vehicle_msgs/msg/VelocityReport (Header and three float32s).
"""
import argparse
import csv
import json
import math
from pathlib import Path
import sqlite3
import struct
import tarfile

import yaml
import zstandard

from prepare_comparison import (read_json, safe_member, sha256, staging_directory,
                                write_report, evidence_root, run_path, build_name)

TOPIC = '/vehicle/status/velocity_status'
TYPE = 'autoware_vehicle_msgs/msg/VelocityReport'
MAX_DB_BYTES = 512 * 1024 * 1024


def decode_velocity(data):
    if len(data) < 28 or data[:2] not in (b'\x00\x01', b'\x00\x00'):
        raise ValueError('Expected CDR1 little/big-endian VelocityReport')
    endian = '<' if data[:2] == b'\x00\x01' else '>'
    sec, nanosec, length = struct.unpack_from(endian + 'iII', data, 4)
    if nanosec >= 1_000_000_000 or not 1 <= length <= len(data) - 16:
        raise ValueError('Invalid Header stamp/frame_id length')
    if data[16 + length - 1] != 0:
        raise ValueError('Header frame_id is not null terminated')
    frame_id = data[16:16 + length - 1].decode('utf-8')
    offset = (16 + length + 3) & ~3
    if len(data) != offset + 12:
        raise ValueError('VelocityReport layout differs from supported message definition')
    longitudinal, lateral, heading = struct.unpack_from(endian + 'fff', data, offset)
    if not all(math.isfinite(v) for v in (longitudinal, lateral, heading)):
        raise ValueError('Non-finite velocity data')
    return {'sim_s': sec + nanosec * 1e-9, 'speed_mps': abs(longitudinal),
            'longitudinal_mps': longitudinal, 'frame_id': frame_id}


def analyze(samples, onset, threshold):
    if any(b['sim_s'] < a['sim_s'] for a, b in zip(samples, samples[1:])):
        raise ValueError('Velocity clock reset/reordered; select a verified clock segment before analysis')
    pre = [s for s in samples if onset - 5 <= s['sim_s'] < onset]
    post = [s for s in samples if onset <= s['sim_s'] <= onset + 5]
    if not pre or not post:
        raise ValueError('Missing pre-fault or post-fault velocity observations')
    last, first = pre[-1], post[0]
    recent = [s for s in pre if s['sim_s'] >= onset - 1]
    gaps = [b['sim_s'] - a['sim_s'] for a, b in zip(recent, recent[1:])]
    nearest_gap = onset - last['sim_s']
    pre_span = recent[-1]['sim_s'] - recent[0]['sim_s'] if recent else 0
    well_sampled = nearest_gap <= .25 and pre_span >= .8 and max(gaps, default=999) <= .25
    stationary = well_sampled and all(s['speed_mps'] <= threshold for s in recent)
    if stationary:
        conclusion = 'Already at/below the scoring stop threshold for the sampled second before fault onset.'
    elif nearest_gap > .25:
        conclusion = 'Pre-fault sample is stale; motion at fault onset is inconclusive.'
    elif last['speed_mps'] > threshold:
        conclusion = 'Latest fresh pre-fault sample was above the scoring stop threshold.'
    else:
        conclusion = 'Latest pre-fault sample was at/below threshold; a full stationary second is not established.'
    return {'conclusion': conclusion, 'already_below_threshold_pre_fault_1s': stationary,
            'pre_fault_1s_well_sampled': well_sampled,
            'pre_fault_1s_samples': len(recent), 'pre_fault_1s_span_s': pre_span,
            'pre_fault_1s_min_speed_mps': min(s['speed_mps'] for s in recent) if recent else None,
            'pre_fault_1s_max_speed_mps': max(s['speed_mps'] for s in recent) if recent else None,
            'last_pre_fault_sample': dict(last, relative_s=last['sim_s'] - onset),
            'first_post_fault_sample': dict(first, relative_s=first['sim_s'] - onset),
            'stop_threshold_mps': threshold}, pre + post


def audit(comparison, side, archive, output):
    comparison, archive, output = comparison.resolve(), archive.resolve(), output.resolve()
    if output.exists():
        raise ValueError('Output already exists; choose a fresh directory')
    provenance = read_json(comparison / 'provenance.json')
    source = provenance['sources'][side]
    if sha256(archive) != source['archive_sha256'] or archive.stat().st_size != source['archive_bytes']:
        raise ValueError('Archive does not match the comparison provenance')
    result_path = run_path(evidence_root(comparison, provenance), source, side) / 'result.json'
    result_record = next(f for f in source['files'] if f['file'].endswith('/result.json'))
    if sha256(result_path) != result_record['sha256']:
        raise ValueError('Retained result changed')
    result = read_json(result_path)
    if result.get('fault', {}).get('type') != 'lidar_dropout':
        raise ValueError('A completed LiDAR-dropout result is required')
    onset = result['fault_score']['fault_start_sim_s']
    threshold = result['fault_score']['stopped_speed_mps']
    if not math.isfinite(onset) or not math.isfinite(threshold) or threshold < 0:
        raise ValueError('Invalid fault onset/threshold')
    output.parent.mkdir(parents=True, exist_ok=True)
    with staging_directory(output.parent) as temporary:
        evidence = temporary / 'evidence'
        evidence.mkdir()
        with tarfile.open(archive, 'r:*') as bundle:
            # Never extract paths supplied by the archive to the filesystem.
            members = {}
            for member in bundle:
                name = safe_member(member.name).as_posix()
                if member.issym() or member.islnk() or name in members:
                    raise ValueError('Archive contains a link or duplicate member')
                members[name] = member
            prefix = source['wrapper_run_id'] + '/rosbag/'
            metadata_member = members[prefix + 'metadata.yaml']
            if not metadata_member.isfile() or metadata_member.size > 1024 * 1024:
                raise ValueError('Invalid bag metadata member')
            metadata = yaml.safe_load(bundle.extractfile(metadata_member).read())['rosbag2_bagfile_information']
            if metadata['storage_identifier'] != 'sqlite3' or metadata['compression_format'] != 'zstd':
                raise ValueError('Expected zstd-compressed SQLite3 bag')
            paths = metadata['relative_file_paths']
            if len(paths) != 1:
                raise ValueError('This audit currently requires a single bag data file')
            relative = safe_member(paths[0]).as_posix()
            member_name = prefix + relative
            member = members[member_name]
            if not member.isfile():
                raise ValueError('Expected regular bag data member')
            db = temporary / 'bag.db3'
            total = 0
            with bundle.extractfile(member) as compressed, zstandard.ZstdDecompressor().stream_reader(compressed) as reader, db.open('wb') as stream:
                while block := reader.read(1024 * 1024):
                    total += len(block)
                    if total > MAX_DB_BYTES:
                        raise ValueError('Decompressed bag exceeds audit limit')
                    stream.write(block)
        # Read a finalized local copy, never a running recorder's database.
        connection = sqlite3.connect(db.as_uri() + '?mode=ro&immutable=1', uri=True)
        try:
            if connection.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('SQLite integrity check failed')
            topics = connection.execute('SELECT id,type,serialization_format FROM topics WHERE name=?', (TOPIC,)).fetchall()
            if len(topics) != 1 or topics[0][1:] != (TYPE, 'cdr'):
                raise ValueError('Unexpected velocity topic/type/serialization')
            samples = [decode_velocity(data) for (data,) in connection.execute(
                'SELECT data FROM messages WHERE topic_id=? ORDER BY timestamp,id', (topics[0][0],))]
        finally:
            connection.close()
        expected = next(t['message_count'] for t in metadata['topics_with_message_count'] if t['topic_metadata']['name'] == TOPIC)
        if len(samples) != expected:
            raise ValueError('Decoded velocity message count differs from bag metadata')
        summary, selected = analyze(samples, onset, threshold)
        summary.update({'side': side, 'run_id': source['run_id'], 'fault_onset_sim_s': onset,
                        'scored_time_to_stop_s': result['fault_score']['time_to_stop_s'],
                        'archive_sha256': source['archive_sha256'], 'bag_member': member_name,
                        'decompressed_db_sha256': sha256(db), 'velocity_messages_decoded': len(samples),
                        'clock': 'VelocityReport.header.stamp simulation time, same clock used by runner scoring',
                        'speed_definition': 'abs(longitudinal_velocity), same as the runner',
                        'scope': 'Message-level review; not independent ground-truth or a causal safety certification.'})
        write_report(evidence / 'summary.json', json.dumps(summary, indent=2) + '\n')
        with (evidence / 'samples.csv').open('w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=['sim_s','relative_s','speed_mps','longitudinal_mps','frame_id'])
            writer.writeheader()
            writer.writerows(dict(s, relative_s=s['sim_s'] - onset) for s in selected)
        write_report(evidence / 'review.md', '\n'.join([
            f'# {build_name(result)} pre-fault velocity review', '', summary['conclusion'], '',
            f'- Fault onset: {onset:.9f} simulated seconds (first reported dropped scan).',
            f'- Stop threshold: {threshold} m/s; scored stop time: {summary["scored_time_to_stop_s"]} s.',
            f'- Last pre-fault sample: {summary["last_pre_fault_sample"]["relative_s"]:.6f} s relative, '
            f'{summary["last_pre_fault_sample"]["speed_mps"]:.6f} m/s.',
            f'- First post-fault sample: {summary["first_post_fault_sample"]["relative_s"]:.6f} s relative, '
            f'{summary["first_post_fault_sample"]["speed_mps"]:.6f} m/s.',
            f'- Velocity messages decoded: {len(samples)}; count matches metadata.', '',
            'See `samples.csv` for every recorded velocity sample within five seconds of fault onset '
            'and `summary.json` for source hashes and sampling checks. Original scoring and evidence '
            'are unchanged. A vehicle already below threshold cannot demonstrate braking from motion.', '',
            'The decoder accepts only the documented CDR1 VelocityReport layout and rejects other '
            'layouts. Definitions: [VelocityReport](https://github.com/autowarefoundation/autoware_msgs/blob/main/autoware_vehicle_msgs/msg/VelocityReport.msg), '
            '[ROS 2 Humble Header](https://github.com/ros2/common_interfaces/blob/humble/std_msgs/msg/Header.msg).',
            'No simulation was started; the database was decompressed to a disposable local copy.'
        ]) + '\n')
        evidence.rename(output)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--comparison-dir', type=Path, required=True)
    parser.add_argument('--side', choices=('a', 'b', 'autoware-snapshot-c200559', 'autoware-1.8.0'), required=True)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        side = {'autoware-snapshot-c200559': 'a', 'autoware-1.8.0': 'b'}.get(args.side, args.side)
        summary = audit(args.comparison_dir, side, args.archive, args.output_dir)
    except (OSError, ValueError, KeyError, sqlite3.Error, tarfile.TarError, zstandard.ZstdError) as exc:
        parser.exit(2, f'Velocity review failed: {exc}\n')
    print(summary['conclusion'])
    print(f'Report: {args.output_dir / "review.md"}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
