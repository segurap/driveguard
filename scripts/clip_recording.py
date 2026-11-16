#!/usr/bin/env python3
"""Create drive-only videos and a compact archive from a finalized recorded run."""
import argparse
import bisect
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tarfile


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def milestones(root):
    precise = root / 'events.json'
    if precise.is_file():
        events = json.loads(precise.read_text())
        if all(k in events for k in ('engaged', 'driving_ended')):
            return events['engaged']['unix_s'], events['driving_ended']['unix_s'], 'events.json'
    results = list((root / 'results').glob('*/result.json'))
    if len(results) != 1:
        raise ValueError('Expected exactly one result.json')
    reference = datetime.fromisoformat(json.loads(results[0].read_text())['started_at'])
    if reference.utcoffset() != timedelta(0):
        raise ValueError('Legacy runner timestamp mapping requires UTC started_at')
    day = reference.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    previous = reference.timestamp() - 1
    found = {}
    for line in (root / 'runner.log').read_text(errors='replace').splitlines():
        match = re.match(r'^\[(\d\d):(\d\d):(\d\d)\] (.*)', line)
        if not match:
            continue
        hour, minute, second = map(int, match.groups()[:3])
        stamp = (day + timedelta(hours=hour, minutes=minute, seconds=second)).timestamp()
        if stamp < previous:
            day += timedelta(days=1)
            stamp += 86400
        previous = stamp
        if match[4] == 'Engaged, driving':
            found['engaged'] = stamp
        elif match[4] == 'Shutting down Autoware and AWSIM':
            found['ended'] = stamp
    if len(found) != 2:
        raise ValueError('No engagement/end milestones; use the full archive to inspect this run')
    return found['engaged'], found['ended'], 'UTC runner.log (one-second precision)'


def media_info(path):
    result = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v:0',
                             '-show_entries', 'format=duration:stream=nb_read_frames,avg_frame_rate',
                             '-of', 'json', str(path)], capture_output=True, text=True,
                            timeout=180, check=True)
    info = json.loads(result.stdout)
    if not info.get('streams') or int(info['streams'][0].get('nb_read_frames', 0)) <= 0:
        raise ValueError(f'No readable frames in {path}')
    duration = float(info['format']['duration'])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('Invalid video duration')
    return duration, int(info['streams'][0]['nb_read_frames'])


def camera_range(path, engaged, ended, before, after, duration, frame_count):
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if len(rows) != frame_count or any(row['frame'] != i for i, row in enumerate(rows)):
        raise ValueError('Camera timing does not match encoded frame count')
    times = [float(row['captured_unix_s']) for row in rows]
    media = [float(row['media_s']) for row in rows]
    if any(not math.isfinite(x) for x in times + media):
        raise ValueError('Non-finite camera timing')
    if any(b <= a for a, b in zip(times, times[1:])) or any(b <= a for a, b in zip(media, media[1:])):
        raise ValueError('Camera clock moved backwards or timing is not monotonic')
    if times[0] > engaged or times[-1] < ended - 2:
        raise ValueError('Camera recording does not cover the drive interval')
    first = max(0, bisect.bisect_right(times, engaged - before) - 1)
    last = min(len(rows) - 1, bisect.bisect_left(times, ended + after))
    end = media[last + 1] if last + 1 < len(rows) else duration
    return media[first], min(end, duration)


def make_clips(root, before=5, after=5, crf=26, camera_start=None, camera_end=None):
    root = root.resolve()
    if json.loads((root / 'status.json').read_text())['state'] != 'complete':
        raise ValueError('Only finalized complete recordings can be clipped; download full evidence for failed runs')
    engaged, ended, source = milestones(root)
    if not all(math.isfinite(x) for x in (engaged, ended)) or ended <= engaged:
        raise ValueError('Invalid engagement/end timing')
    name = f'pre{before}-post{after}-crf{crf}'
    if camera_start is not None:
        name += f'-camera{camera_start:g}-{camera_end:g}'
    target = root / 'clips' / name
    archive = root.parent / f'{root.name}.clips-{name}.tar.gz'
    if target.exists():
        raise ValueError(f'Clip output already exists: {target}; preserve it and choose other settings')
    plans, omitted = [], {}
    window = root / 'awsim-window.mp4'
    if window.is_file():
        log = (root / 'window.log').read_text(errors='replace')
        match = re.search(r'Duration: N/A, start:\s*([0-9.]+)', log)
        if not match:
            raise ValueError('Missing FFmpeg input wall-clock timestamp; refusing to guess window alignment')
        origin = float(match[1])
        duration, _ = media_info(window)
        if origin > engaged or origin + duration < ended - 2:
            raise ValueError('Window recording does not cover the drive interval')
        plans.append((window, max(0, engaged - before - origin),
                      min(duration, ended + after - origin), 'FFmpeg X11 input wall clock'))
    camera = root / 'camera/camera.mp4'
    if camera.is_file():
        duration, frames = media_info(camera)
        if camera_start is not None:
            start, end = camera_start, camera_end
            method = 'manually verified media offsets; margins are included in supplied offsets'
        elif (root / 'camera/timing.jsonl').is_file():
            start, end = camera_range(root / 'camera/timing.jsonl', engaged, ended,
                                      before, after, duration, frames)
            method = 'per-frame wall-clock sidecar; output retains original sampled timing'
        else:
            start = end = None
            omitted['camera/camera.mp4'] = 'Legacy camera has no frame timing; supply verified camera start/end offsets'
        if start is not None:
            if not 0 <= start < end <= duration + 0.05:
                raise ValueError('Camera offsets must be within the video and end after start')
            plans.append((camera, start, min(end, duration), method))
    if not plans:
        raise ValueError('No reliably aligned video. Legacy camera-only runs require --camera-start-seconds and --camera-end-seconds')
    target.mkdir(parents=True)
    manifest = {'source_run': root.name, 'engaged_unix_s': engaged, 'driving_ended_unix_s': ended,
                'milestone_source': source, 'before_s': before, 'after_s': after, 'crf': crf,
                'originals_preserved': True, 'omitted_videos': omitted, 'clips': [],
                'note': 'End milestone is runner shutdown start, not an exact goal-arrival message. '
                        'Margins are clipped to available footage. No ROS bag trimming is performed.'}
    for original, start, end, method in plans:
        output = target / ('window.mp4' if original == window else 'camera.mp4')
        partial = output.with_name(output.stem + '.partial.mp4')
        with (target / (output.stem + '.ffmpeg.log')).open('wb') as log:
            subprocess.run(['ffmpeg', '-nostdin', '-n', '-ss', str(start), '-i', str(original),
                            '-t', str(end - start), '-map', '0:v:0', '-an', '-c:v', 'libx264',
                            '-threads', '2', '-preset', 'veryfast', '-crf', str(crf),
                            '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(partial)],
                           stdout=log, stderr=subprocess.STDOUT, timeout=900, check=True)
        duration, frames = media_info(partial)
        if abs(duration - (end - start)) > 1:
            raise ValueError('Encoded clip duration differs from requested interval')
        partial.replace(output)
        manifest['clips'].append({'source': str(original.relative_to(root)),
                                  'source_sha256': digest(original), 'source_start_s': start,
                                  'source_end_s': end, 'alignment': method,
                                  'clip': str(output.relative_to(root)), 'sha256': digest(output),
                                  'duration_s': duration, 'frames': frames})
    shutil.copy2(__file__, target / 'clipping-helper.py')
    (target / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    partial_archive = archive.with_suffix(archive.suffix + '.tmp')
    with tarfile.open(partial_archive, 'w:gz') as bundle:
        for path in sorted(root.rglob('*')):
            if path.is_symlink():
                raise ValueError(f'Unexpected symlink in evidence: {path}')
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            if relative.parts[0] == 'clips' and not path.is_relative_to(target):
                continue
            if path.suffix.lower() in ('.mp4', '.png') and not path.is_relative_to(target):
                continue
            bundle.add(path, arcname=str(Path(root.name) / relative), recursive=False)
        outer = root.parent / f'{root.name}.supervisor.log'
        if outer.is_file() and not outer.is_symlink():
            bundle.add(outer, arcname=outer.name)
    partial_archive.replace(archive)
    return {'archive': str(archive), 'bytes': archive.stat().st_size,
            'sha256': digest(archive), 'manifest': str(target / 'manifest.json'),
            'omitted_videos': omitted}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--before', type=int, default=5)
    parser.add_argument('--after', type=int, default=5)
    parser.add_argument('--crf', type=int, default=26)
    parser.add_argument('--camera-start-seconds', type=float)
    parser.add_argument('--camera-end-seconds', type=float)
    args = parser.parse_args(argv)
    if not 0 <= args.before <= 3600 or not 0 <= args.after <= 3600 or not 0 <= args.crf <= 51:
        parser.error('Margins must be 0..3600 seconds; CRF must be 0..51')
    if (args.camera_start_seconds is None) != (args.camera_end_seconds is None):
        parser.error('Supply both manually verified camera offsets')
    if args.camera_start_seconds is not None and not all(math.isfinite(v) for v in
            (args.camera_start_seconds, args.camera_end_seconds)):
        parser.error('Camera offsets must be finite')
    if args.camera_start_seconds is not None and not 0 <= args.camera_start_seconds < args.camera_end_seconds:
        parser.error('Camera offsets must be nonnegative and increasing')
    root = args.run_dir.resolve()
    with (root.parent / f'.{root.name}.clipping.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            print(json.dumps(make_clips(root, args.before, args.after, args.crf,
                                        args.camera_start_seconds, args.camera_end_seconds)))
        except Exception as exc:
            parser.exit(2, f'Clip export failed: {exc}\nOriginal recordings remain unchanged.\n')


if __name__ == '__main__':
    main()
