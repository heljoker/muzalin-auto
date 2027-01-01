"""Offline FFmpeg graphics gate, independent of the private anime catalog."""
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
import pipeline


def main():
    cfg = yaml.safe_load((root/'config.yaml').read_text())
    cfg.update(video_sources={}, music_file='')
    lines = [
        ('opening_hook', '3 layers shape this engineering test. First, the grid sets a reference for motion.'),
        ('body', 'Look at the blue highlight in the center. Watch how the light moves across the grid as the seconds pass.'),
        ('body', 'The second layer is a moving glow. Its changing position gives a sense of depth without any stock footage.'),
        ('mid_hook', 'But what happens when the words start moving too? The third layer puts individual words on the screen.'),
        ('body', 'Each word follows the timing of the test signal. The animation changes while the edges of the screen stay clear.'),
        ('audience_question', 'Which color would you choose for captions on your phone? Tell us in the comments.'),
        ('final_cta', 'Like this test, subscribe for more, and share it with your friends.')]
    scenes = [dict(role=r, narration=t, visual_type='infographic', visual_query='grid') for r,t in lines]
    job = dict(id='fixture', topic={}, draft=dict(title='Fixture', description='Offline only',
               scenes=scenes, keywords=['layers','motion','grid','glow','animation']))
    durations = [8,11,11,10,10,7,6]
    words = []
    for (_, text), duration in zip(lines, durations):
        start = words[-1][2] if words else 0
        tokens = text.split()
        step = duration / len(tokens)
        words.extend((word, start+i*step, start+(i+1)*step) for i,word in enumerate(tokens))
    audio = dict(words=words, durs=durations)
    with tempfile.TemporaryDirectory() as td, patch.object(pipeline.yt, 'upload', return_value='fixture') as upload, \
            patch.object(pipeline.build, 'find_clip', side_effect=AssertionError) as search, patch.object(pipeline.build, 'increment_usage'), \
            patch.object(pipeline.tts, 'synth_scenes', return_value=audio), \
            patch.object(pipeline.tts, 'enforce_min_duration', return_value=audio):
        out = Path(td)
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=250:duration=63',
                        str(out/'narration.mp3')], check=True)
        start = time.monotonic()
        pipeline.prepare_voice(job, cfg, out)
        result = pipeline.render_draft(job, cfg, out)
        upload.assert_not_called()
        search.assert_not_called()
        assets = result['assets']
        assert result['seconds'] == 63 and {a['scene'] for a in assets} == set(range(7))
        assert all(a['provider'] == 'generated_graphic' and 0 < a['duration'] <= 3.001 for a in assets)
        assert abs(sum(a['duration'] for a in assets) - 63) < .001
        print('wall seconds', round(time.monotonic()-start,2), 'max child RSS', resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        print('workspace bytes', sum(p.stat().st_size for p in out.iterdir()))


if __name__ == '__main__':
    main()
