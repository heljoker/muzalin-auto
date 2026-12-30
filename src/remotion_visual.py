"""Compose validated local anime clips on the existing post-TTS frame clock."""
import json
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


def render(workdir, clips, counts, width, height, fps, technical, *, motions=None):
    from motion_director import GESTURES, blink_frames
    executable = PROJECT / 'node_modules/.bin/remotion'
    if not executable.is_file():
        raise RuntimeError('Remotion не установлен в среде рендера')
    output = workdir.resolve() / 'silent.mp4'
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
