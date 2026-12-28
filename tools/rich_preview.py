"""Offline silent preview of the authored heating cutaway through build_video."""
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import build
import subs

WIDTH, HEIGHT = 720, 1280


def ff(*args):
    subprocess.run(['ffmpeg','-nostdin','-v','error','-y', *map(str,args)], check=True)


def render(folder, mode="heat_pump_cycle"):
    touch = mode == "capacitive_touch"
    duration = 11 if touch else 12
    title = "Touchscreen-Cutaway" if touch else "Heat-Pump-Rich-Cutaway"
    folder.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as directory, patch.object(build,'increment_usage'), patch.object(
            build,'find_clip',side_effect=AssertionError('Network lookup in fixture')):
        workdir = Path(directory)
        scene = dict(mechanism=mode, visual_type='infographic',
                     narration=('A phone touchscreen measures mutual capacitance between electrodes.' if touch
                                else 'In heating mode a heat pump moves heat through its refrigerant circuit.'))
        ff('-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t',duration,workdir/'narration.mp3')
        def captions(_):
            subs.build_ass([],workdir/'subs.ass',WIDTH,HEIGHT,50,300,scene_durations=[duration],keyword_pulse=True)
        video = build.build_video([scene],[duration],workdir,dict(width=WIDTH,height=HEIGHT),
                                  'portrait',{},captions)
        destination = folder/(title+'.mp4')
        ff('-i',video,'-map','0:v:0','-c:v','copy',destination)
        ff('-xerror','-i',destination,'-map','0:v:0','-f','null','-')
        ff('-i',destination,'-vf',"select='eq(n,18)+eq(n,100)+eq(n,195)+eq(n,297)',scale=360:640,tile=2x2",
           '-frames:v','1',folder/(title+'-Frames.png'))


if __name__ == '__main__':
    import resource
    import time

    start = time.monotonic()
    render(Path(sys.argv[1]).resolve(), sys.argv[2] if len(sys.argv) > 2 else 'heat_pump_cycle')
    parent = resource.getrusage(resource.RUSAGE_SELF)
    child = resource.getrusage(resource.RUSAGE_CHILDREN)
    print(f'wall={time.monotonic()-start:.2f}s cpu={parent.ru_utime+parent.ru_stime+child.ru_utime+child.ru_stime:.2f}s '
          f'python_peak_RSS={parent.ru_maxrss} KiB child_peak_RSS={child.ru_maxrss} KiB')
