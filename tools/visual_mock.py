"""Render a silent 15s before/after fixture using the normal video builder."""
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import build
import subs
from scene_diagrams import diagram_spec

W, H = 540, 960
LINES = [
    ('A heat pump moves warmth from outdoor air into the room.',
     'flow', 'Where heat goes', ['Outdoor air', 'Refrigerant loop', 'Indoor air']),
    ('A heater makes heat. A heat pump moves heat.',
     'compare', 'Two ways to heat a room', ['Heater makes heat', 'Heat pump moves heat']),
    ('Outside, air passes over metal fins and warms the refrigerant.',
     'layers', 'Inside the outdoor coil', ['Air passes over fins', 'Metal transfers heat', 'Refrigerant warms']),
]
KEYWORDS = ['heat', 'refrigerant', 'fins', 'air']


def ff(*args):
    subprocess.run(['ffmpeg', '-v', 'error', '-y', *map(str, args)], check=True)


def render(destination, enabled):
    scenes = [dict(role='body', narration=line, visual_type='infographic',
              diagram=dict(mode=mode, heading=title, labels=labels))
              for line, mode, title, labels in LINES]
    for scene, icons in zip(scenes, [['air','coil','room'], ['heater','pump'], ['air','fins','fluid']]):
        scene['diagram']['icons'] = icons
    words = []
    for i, (text, *_) in enumerate(LINES):
        tokens = text.split()
        interval = 4.7 / len(tokens)
        words.extend((token, 5*i+j*interval, 5*i+(j+1)*interval-.04)
                     for j, token in enumerate(tokens))
    with tempfile.TemporaryDirectory() as directory, patch.object(build, 'increment_usage'):
        out = Path(directory)
        ff('-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', '15', out/'narration.mp3')
        def captions(fallback):
            if enabled:
                fallback = {i for i in fallback if not diagram_spec(scenes[i])}
            subs.build_ass(words, out/'subs.ass', W, H, 37, 241, keywords=KEYWORDS,
                           coral_ranges=[(10, 15)], scene_durations=[5]*3, centered_scenes=fallback)
        final = build.build_video(scenes, [5]*3, out, dict(width=W,height=H), 'portrait',
                                  {'thematic_diagrams':enabled}, prepare_captions=captions)
        ff('-i', final, '-map', '0:v', '-c:v', 'copy', destination)


if __name__ == '__main__':
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for label, enabled in [('before',False), ('after',True)]:
        if enabled or not (out/'before.mp4').exists():
            render(out/(label+'.mp4'), enabled)
    ff('-i',out/'before.mp4','-i',out/'after.mp4','-filter_complex','hstack',
       '-c:v','libx264','-crf','21','-movflags','+faststart',out/'muzalinAI-visual-comparison.mp4')
    ff('-i',out/'muzalinAI-visual-comparison.mp4','-vf',
       "select='eq(n,90)+eq(n,240)+eq(n,390)',scale=648:576,tile=1x3",'-frames:v','1',
       out/'muzalinAI-visual-contact-sheet.png')
