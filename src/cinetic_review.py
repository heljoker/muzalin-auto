"""Cinetic Studio 3.1.0, adapted from review.cadence and study.first_look.
Leonxlnx/cinetic@07e41b240ad41e3831732b2257e491882b6c4ef3
Copyright (c) 2026 Leonxlnx. MIT, see licenses/Cinetic-Studio.txt.
Only for short, locally rendered constant-rate control clips.
"""
import json
import subprocess
from bisect import bisect_right


class CadenceError(ValueError):
    pass


def cadence(src, fps, expected):
    raw = subprocess.run([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'packet=pts_time', '-of', 'json', str(src)
    ], check=True, capture_output=True, timeout=15).stdout
    # Presentation order differs from packet order for B-frames.
    packets = json.loads(raw)['packets']
    pts = sorted(float(p['pts_time']) for p in packets if 'pts_time' in p)
    if not pts or len(pts) != len(packets) or len(pts) != expected:
        raise CadenceError('SAMPLE_FRAME_COUNT')
    if abs(pts[0] * fps) > .15 or any(
        abs((b - a) * fps - 1) > .15 for a, b in zip(pts, pts[1:])
    ):
        raise CadenceError('SAMPLE_TIMING')
    return pts


def first_look(src, pts, fps):
    """Sample each slot midpoint. Reuse frames for unusually short shots."""
    from PIL import Image
    from io import BytesIO

    duration = pts[-1] + 1 / fps
    split = min(6., duration / 3)
    for name, side, start, end in [('open', 4, 0, split), ('rest', 5, split, duration)]:
        picks = [max(0, bisect_right(pts, round(start + (i + .5) * (end-start) / side**2, 6)) - 1)
                 for i in range(side**2)]
        unique = sorted(set(picks))
        select = '+'.join(f'eq(n,{i})' for i in unique)
        filt = f"select='{select}',scale=256:256:force_original_aspect_ratio=decrease,tile={len(unique)}x1"
        data = subprocess.run([
            'ffmpeg', '-nostdin', '-v', 'error', '-i', str(src), '-vf', filt,
            '-frames:v', '1', '-f', 'image2pipe', '-c:v', 'png', '-'
        ], check=True, capture_output=True, timeout=20).stdout
        with Image.open(BytesIO(data)) as strip:
            w, h = strip.width // len(unique), strip.height
            grid = Image.new('RGB', (side*w, side*h))
            for i, index in enumerate(picks):
                x = unique.index(index)*w
                grid.paste(strip.crop((x, 0, x+w, h)), (i % side*w, i // side*h))
            out = BytesIO()
            grid.save(out, 'JPEG', quality=85)
            yield name+'.jpg', out.getvalue()
