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


def render(folder):
    folder.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as directory, patch.object(build,'increment_usage'), patch.object(
            build,'find_clip',side_effect=AssertionError('Network lookup in fixture')):
        workdir = Path(directory)
        scene = dict(mechanism='heat_pump_cycle', visual_type='infographic',
                     narration='In heating mode a heat pump moves heat through its refrigerant circuit.')
        ff('-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','12',workdir/'narration.mp3')
        def captions(_):
            subs.build_ass([],workdir/'subs.ass',WIDTH,HEIGHT,50,300,scene_durations=[12],keyword_pulse=True)
        video = build.build_video([scene],[12],workdir,dict(width=WIDTH,height=HEIGHT),
                                  'portrait',{},captions)
        destination = folder/'Heat-Pump-Rich-Cutaway.mp4'
        ff('-i',video,'-map','0:v:0','-c:v','copy',destination)
        ff('-xerror','-i',destination,'-map','0:v:0','-f','null','-')
        ff('-i',destination,'-vf',"select='eq(n,60)+eq(n,150)+eq(n,240)+eq(n,330)',scale=360:640,tile=2x2",
           '-frames:v','1',folder/'Heat-Pump-Rich-Cutaway-Frames.png')


if __name__ == '__main__':
    render(Path(sys.argv[1]).resolve())
