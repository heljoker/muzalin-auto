"""Six-chapter offline Long gate. Synthetic local footage and tone only."""
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import yaml

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'src'))
import long_form
from video_providers import VideoAsset


def fixture(url, target):
    # The two-second loop must stay animated without fading to black at each cut.
    color = url.rsplit('/',1)[1]
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',
                    f'color=c={color}:s=640x360:r=30:d=2','-vf',
                    "drawgrid=w=64:h=60:color=white@0.12,drawbox=x=60:y=50:w=500:h=250:t=3:c=cyan,eq=brightness='0.04*(1-cos(PI*t))':eval=frame",
                    '-c:v','libx264',str(target)],check=True)


def main():
    cfg = yaml.safe_load((root/'config.yaml').read_text())
    lines = [('opening_hook','6 chapters'), ('body','Mechanism'), ('body','Comparison'),
             ('mid_hook','What changes?'), ('audience_question','What would you choose? Tell us in the comments.'),
             ('final_cta','Like, subscribe and share with friends.')]
    colors = ['101827','24344B','28344B','192033','171B28','223545']
    chapters = [dict(title=text, paragraphs=[dict(role=role,narration=text,visual_query=colors[i])])
                for i,(role,text) in enumerate(lines)]
    job = dict(id='fixture', kind='long', topic={}, draft=dict(title='Fixture', description='Offline only',
               chapters=chapters, keywords=['chapters','mechanism','comparison','choose','friends']))
    audio = dict(words=[(t,60*i+.1,60*i+3) for i,(_,t) in enumerate(lines)], durs=[60]*6)
    assets = [VideoAsset('https://example.invalid/'+c,'fixture',c,'test only') for c in colors]
    with tempfile.TemporaryDirectory() as td, patch.object(long_form.yt, 'upload', return_value='fixture') as upload, \
            patch.object(long_form.build, 'find_clip', side_effect=assets), patch.object(long_form.build, 'download',side_effect=fixture), \
            patch.object(long_form.build, 'increment_usage'), patch.object(long_form.tts, 'synth_scenes', return_value=audio):
        out = Path(td)
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=250:duration=360',
                        str(out/'narration.mp3')], check=True)
        start = time.monotonic()
        long_form.prepare_voice(job, cfg, out)
        result = long_form.render_draft(job, cfg, out)
        upload.assert_called_once()
        assert result['seconds'] == 360 and len(result['assets']) == 6
        print('wall seconds', round(time.monotonic()-start,2), 'max child RSS', resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        print('workspace bytes', sum(p.stat().st_size for p in out.iterdir()))


if __name__ == '__main__':
    main()
