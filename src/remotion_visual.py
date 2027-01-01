"""Compose validated local anime clips on the existing post-TTS frame clock."""
import json
from itertools import groupby
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


PROJECT = Path(__file__).resolve().parents[1] / 'visuals/remotion'


def _check_gesture(path):
    from PIL import Image
    with Image.open(path, formats=('PNG',)) as image:
        if image.mode != 'RGBA':
            raise ValueError('Жест требует слоя RGBA')
        alpha = image.getchannel('A').histogram()
        pixels = image.width * image.height
        if sum(alpha[:9]) < pixels * .01 or sum(alpha[128:]) < pixels * .01:
            raise ValueError('Жест требует видимого объекта на прозрачном фоне')


def render(workdir, clips, counts, width, height, fps, technical, *, motions=None, checkpoint=None):
    """Keep the original global frame rounding when splitting Long by chapter."""
    if not motions or not any('chapter' in m for m in motions):
        return _render(workdir, clips, counts, width, height, fps, technical, motions=motions)
    chapters = [m.get('chapter') for m in motions]
    if (len(motions) != len(counts) or any(type(c) is not int or c < 0 for c in chapters)
            or chapters != sorted(chapters)):
        raise ValueError('Нарушена последовательность глав')
    with tempfile.TemporaryDirectory(prefix='chapters-', dir=workdir) as folder:
        root = Path(folder).resolve()
        entries = []
        for n, (_, group) in enumerate(groupby(range(len(counts)), key=chapters.__getitem__)):
            ids = list(group)
            part = root / f'part-{n}.mp4'
            if checkpoint:
                from art_bridge import digest
                keys, parts, pending, hits, remaining = checkpoint
                key = digest([keys[i] for i in ids])
                if key in parts:
                    part.write_bytes(parts[key])
                    hits.update(ids)
            if not part.exists():
                try:
                    _render(workdir, [clips[i] for i in ids], [counts[i] for i in ids], width, height, fps,
                            [technical[i] for i in ids], motions=[motions[i] for i in ids], output=part)
                except subprocess.SubprocessError as error:
                    raise RuntimeError(f'Ошибка рендера главы {chapters[ids[0]] + 1}') from error
            if checkpoint and sum(map(len, pending.values()))+part.stat().st_size <= remaining:
                pending[key] = parts[key] if key in parts else part.read_bytes()
            entries.append(f"file '{part.name}'\n")
        (root/'list.txt').write_text(''.join(entries), encoding='utf-8')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '1',
                        '-i', 'list.txt', '-c', 'copy', str(workdir.resolve()/'silent.mp4')],
                       cwd=root, check=True, timeout=180)


def _render(workdir, clips, counts, width, height, fps, technical, *, motions=None, output=None):
    from motion_director import GESTURES, blink_frames
    executable = PROJECT / 'node_modules/.bin/remotion'
    if not executable.is_file():
        raise RuntimeError('Remotion не установлен в среде рендера')
    output = output or workdir.resolve() / 'silent.mp4'
    with tempfile.TemporaryDirectory(prefix='remotion-', dir=workdir) as folder:
        root = Path(folder).resolve()
        public = root / 'assets'
        public.mkdir()
        shots = []
        for i, frames in enumerate(counts):
            if frames < 1:
                raise ValueError('План Remotion должен содержать хотя бы один кадр')
            filename = f'shot-{i}.mp4'
            shutil.copyfile(workdir / clips[i], public / filename)
            shot = dict(file=filename, frames=frames, lead=technical[i])
            if motions is not None:
                motion = dict(motions[i])
                onset = round(motion.pop('cue') * fps)
                if motion['kind'] == 'character_blink':
                    motion['blinkFrames'] = blink_frames(frames - onset, fps)
                if motion['kind'] not in ('hold', 'mechanism'):
                    if not 0 <= onset <= frames - 8:
                        raise ValueError('Техническому движению не хватает кадров после произнесённого сигнала')
                    if motion['kind'] in GESTURES:
                        _check_gesture(motion['file'])
                    sprite = f'layer-{i}.png'
                    shutil.copyfile(motion['file'], public / sprite)
                    motion['file'] = sprite
                shot['motion'] = dict(motion, onset=onset)
            shots.append(shot)
        props = root / 'timeline.json'
        props.write_text(json.dumps(dict(width=width, height=height, fps=fps, shots=shots)), encoding='utf-8')
        if os.getenv('GDRIVE_MODE') in ('SHADOW', 'RECOVERY', 'ACTIVE'):
            try:
                shutil.copyfile(props, workdir/'motion.json')
            except OSError:
                pass  # Archiving must not cancel an otherwise valid render.
        command = [str(executable), 'render', 'index.jsx', 'AnimeTimeline', str(output),
                   '--props=' + str(props), '--public-dir=' + str(public), '--codec=h264',
                   '--pixel-format=yuv420p', '--muted', '--concurrency=2', '--is-production=false',
                   '--license-key=free-license', '--log=error']
        browser = os.getenv('MUZALIN_REMOTION_BROWSER')
        if browser:
            command.append('--browser-executable=' + browser)
        env = {key: os.environ[key] for key in ('PATH', 'HOME', 'TMPDIR', 'TMP', 'TEMP', 'LANG',
                                               'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR') if key in os.environ}
        env.update(DO_NOT_TRACK='1', REMOTION_DISABLE_TELEMETRY='1')
        subprocess.run(command, cwd=PROJECT, check=True, timeout=1200, env=env)
