"""Post-TTS shot planning. Storyboard indices are zero-based and half-open."""
from hashlib import sha256
import math
import re


def normalize(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


MAX_SHOT_SECONDS = 3.


def _bounded(shot, words=()):
    """Prefer speech boundaries. Long gaps and missing timing still need cuts."""
    start, end = shot["start"], shot["end"]
    if end - start <= MAX_SHOT_SECONDS:
        return [shot]
    cuts = [start]
    while end - cuts[-1] > MAX_SHOT_SECONDS:
        remaining = end - cuts[-1]
        ideal = cuts[-1] + remaining / math.ceil(remaining / MAX_SHOT_SECONDS)
        candidates = [time for _, time, _ in words
                      if cuts[-1] + 1 <= time <= cuts[-1] + MAX_SHOT_SECONDS
                      and end - time >= 1]
        cuts.append(min(candidates, key=lambda time: abs(time - ideal)) if candidates else ideal)
    cuts.append(end)
    return [dict(shot, start=left, end=right,
                 phrase=" ".join(word for word, time, _ in words if left <= time < right))
            for left, right in zip(cuts, cuts[1:])]


def plan(words, duration, storyboard, fallback_query=""):
    """Keep the audio clock intact. Use only word boundaries and verified spans."""
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("positive measured audio duration required")
    try:
        valid = bool(words) and all(
            word.strip() and (words[i-1][2] if i else 0) <= start < end <= duration
            for i, (word, start, end) in enumerate(words))
    except (TypeError, ValueError, AttributeError):
        valid = False
    if not valid:
        # Preserve recoverable word starts even if offsets overlap.
        words = [tuple(row) for row in (words or ())
                 if isinstance(row, (list, tuple)) and len(row) == 3
                 and isinstance(row[0], str) and row[0].strip()
                 and isinstance(row[1], (int, float)) and 0 <= row[1] < duration]
        return _bounded(dict(start=0, end=duration, phrase=" ".join(row[0] for row in words), query=fallback_query, prompt=None), words)

    def beat(first, last, query, prompt=None):
        return dict(start=words[first][1] if first else 0,
                    end=words[last][1] if last < len(words) else duration,
                    phrase=" ".join(row[0] for row in words[first:last]), query=query, prompt=prompt)

    cursor, output, seen = 0, [], set()
    for shot in storyboard if isinstance(storyboard, list) else []:
        if not isinstance(shot, dict):
            break
        first, last = shot.get("first"), shot.get("last")
        fields = [shot.get(key) for key in ("object", "action", "framing", "effect")]
        if (type(first) is not int or type(last) is not int or first != cursor
                or not first < last <= len(words)
                or not all(isinstance(x, str) and normalize(x) for x in fields)):
            break
        subject, action, framing, effect = (x.strip() for x in fields)
        signature = normalize(f"{subject} {action} {effect}")
        candidate = beat(first, last, f"{subject} {action}",
                         f"{framing} of {subject}. Show {action}, with {effect} visible. No text overlay.")
        if (signature in seen or not 1 <= candidate["end"] - candidate["start"] <= 3
                or normalize(candidate["phrase"]) != normalize(str(shot.get("phrase", "")))):
            break
        seen.add(signature)
        candidate["typography"] = shot.get("typography")
        output.append(candidate)
        cursor = last
    if cursor == len(words):
        return output

    first, output = 0, []
    for index, (word, _, _) in enumerate(words[:-1], 1):
        candidate = beat(first, index, fallback_query)
        if (word.endswith((".", "!", "?", ";", ",", ":"))
                and candidate["end"] - candidate["start"] >= 1
                and duration - candidate["end"] >= 1):
            output.append(candidate)
            first = index
    return [part for shot in [*output, beat(first, len(words), fallback_query)]
            for part in _bounded(shot, words)]


class ShotAssets:
    """Reject repeated canonical source IDs or identical content."""
    def __init__(self):
        self.sources = set()
        self.digests = set()

    def claim(self, source_id, content):
        if not source_id or not content:
            return False
        digest = sha256(content).hexdigest()
        if source_id in self.sources or digest in self.digests:
            return False
        self.sources.add(source_id)
        self.digests.add(digest)
        return True


def recent_assets(state, current_id):
    """Compact worker exclusion list from the three most recent archived Shorts."""
    jobs = [job for key in ('completed', 'legacy_jobs') for job in state.get(key, [])
            if isinstance(job, dict) and job.get('id') != current_id and job.get('kind') == 'short'
            and isinstance(job.get('assets'), list) and job['assets']]
    def timestamp(job):
        value = job.get('archived_at', job.get('completed_at', 0))
        return value if type(value) in (int, float) and math.isfinite(value) else 0
    windows = sorted(jobs, key=timestamp, reverse=True)[:3]
    seen = {}
    for job in windows:
        for row in job['assets']:
            if not isinstance(row, dict):
                continue
            provider, asset_id, digest = (row.get(key) for key in ('provider', 'asset_id', 'sha256'))
            if (isinstance(provider, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,32}', provider)
                    and provider != 'generated_graphic'
                    and isinstance(asset_id, str) and re.fullmatch(r'[a-zA-Z0-9._-]{1,64}', asset_id)
                    and isinstance(digest, str) and re.fullmatch(r'[a-f0-9]{64}', digest)):
                seen[(provider, asset_id)] = digest
    return [[provider, asset_id, digest] for (provider, asset_id), digest in list(seen.items())[:96]]


class MotionDefect(ValueError):
    def __init__(self, shots):
        self.shots = shots
        super().__init__('Нет видимого движения объекта на планах: ' + ', '.join(map(str, shots)))


def verify_object_motion(path, motions, counts, fps, *, activity=None):
    """Measure visible changes after the cue, inside the approved sprite or signal route.

    This is a freeze detector, not a check of the underlying mechanical claim.
    A single jump, subtitles, or movement elsewhere must not qualify a shot.
    """
    import subprocess
    from PIL import Image, ImageChops, ImageDraw

    if len(motions) != len(counts):
        raise ValueError('Неполный план проверки движения')
    fractions = [None] * len(counts)
    if all(m['kind'] == 'hold' for m in motions):
        raise ValueError('Нет ни одного анимированного плана')
    events = next((m['rig']['events'] for m in motions if m['kind']=='mechanism'
                   and m['rig']['type'] == 'float_switch'), None)
    if events:
        from motion_director import sample_frames, verify_float
        checkpoints = sample_frames(events, fps)
    else:
        checkpoints = set()
    samples = {}
    # Stream alternate frames in one decode pass. No full-size frames or captions.
    side = 256
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(path),
               '-vf', f'framestep=2,scale={side}:{side}:flags=area', '-fps_mode', 'passthrough',
               '-an', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-']
    errors = []
    start = 0
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        for i, (motion, frames) in enumerate(zip(motions, counts)):
            stop = start + frames
            active = motion['kind'] != 'hold'
            if active:
                onset = start + round(motion['cue'] * fps)
                if motion['kind'] == 'character_blink':
                    from motion_director import blink_frames
                    end = onset + blink_frames(stop-onset, fps)
                else:
                    end = stop
                mask = Image.new('L', (side, side))
                draw = ImageDraw.Draw(mask)
                if motion['kind'] == 'transfer':
                    draw.line([(x*side, y*side) for x, y in motion['points']], fill=255, width=3)
                else:
                    x, y, w, h = motion['box']
                    draw.rectangle((x*side, y*side, (x+w)*side, (y+h)*side), fill=255)
                area = mask.histogram()[255]
                previous = None
                changes = 0
                fractions[i] = 0.
            for frame in range(start + start % 2, stop, 2):
                raw = process.stdout.read(side*side*3)
                if len(raw) != side*side*3:
                    raise ValueError(f'Видеоряд оборвался на плане {i+1}')
                if not active or not onset <= frame < end:
                    continue
                image = Image.frombytes('RGB', (side, side), raw)
                if frame in checkpoints:
                    samples[frame] = image
                if previous is not None:
                    diff = ImageChops.difference(image, previous).convert('L')
                    # Ignore minor H.264 noise. Accumulate gradual motion between updates.
                    fraction = sum(diff.histogram(mask)[22:]) / max(1, area)
                    # Fine contacts occupy a small part of a full assembly. They are
                    # checked independently below, including the stationary fault state.
                    if fraction < (.0004 if motion['kind'] == 'mechanism' else .01):
                        continue
                    changes += 1
                    fractions[i] = max(fractions[i], round(fraction, 4))
                previous = image
            if activity is not None:
                # Samples with a detected change, independent of planned duration.
                activity.append(2*changes/fps if active else 0.)
            if active and changes < 2:
                errors.append(i+1)
            start = stop
        if process.stdout.read(1):
            raise ValueError('Видеоряд длиннее плана движения')
        if process.wait():
            raise ValueError('Не удалось декодировать видеоряд для проверки движения')
    if events:
        verify_float(samples, events, fps)
    if any(motions[n-1]['kind']=='mechanism' for n in errors):
        raise ValueError('Остановилась программная анимация, повтор ImageGen не нужен: '+str(errors))
    if errors:
        raise MotionDefect(errors)
    return fractions


def visual_coverage(assets):
    """Report the duration of selected media, intentional graphics and uncovered time."""
    total = sum(row['duration'] for row in assets)
    media = sum(row['duration'] for row in assets if row.get('sha256'))
    gap = sum(row['visual_gap_seconds'] for row in assets)
    reasons = {}
    for row in assets:
        reason = row.get('fallback_reason')
        if reason:
            reasons[reason] = reasons.get(reason, 0) + 1
    motion = {}
    if any(row.get('motion') for row in assets):
        from motion_director import CHARACTER, EDITORIAL, physical_kinds
        seconds = {}
        for row in assets:
            if row.get('motion_changed_fraction'):
                kind = row.get('motion')
                seconds[kind] = seconds.get(kind, 0.) + row.get('motion_seconds', row['duration'])
        checked = sum(seconds.values())

        def percent(kinds):
            return round(100*sum(seconds.get(kind, 0.) for kind in kinds)/total, 1) if total else 0

        physical = physical_kinds()
        held = sum(row['duration'] for row in assets if row.get('motion') == 'hold')
        motion = dict(motion_percent=round(100*checked/total, 1) if total else 0,
                      physical_percent=percent(physical),
                      character_percent=percent(CHARACTER),
                      object_percent=percent(physical - CHARACTER),
                      editorial_percent=percent(EDITORIAL),
                      hold_seconds=round(held, 2))
        if total and all('active_seconds' in row for row in assets):
            motion['active_frame_percent'] = round(100*sum(row['active_seconds'] for row in assets)/total, 1)
        if total and all(row.get('art_direction') == 'brand_anime' for row in assets):
            story = sum(row['duration'] for row in assets if row.get('motion') != 'mechanism')
            reveals = sum(row['duration'] for row in assets if row.get('motion') == 'reveal')
            motion.update(anime_percent=round(100*story/total, 1), reveal_seconds=round(reveals, 2))
    return {
        **motion,
        'media_percent': round(100 * media / total, 1) if total else 0,
        'graphic_percent': round(100 * max(0, total - media - gap) / total, 1) if total else 0,
        'gap_seconds': round(gap, 2),
        'fallback_percent': round(100 * (total - media) / total, 1) if total else 0,
        'reasons': reasons,
    }
