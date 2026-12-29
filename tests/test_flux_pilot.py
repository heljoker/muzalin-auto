from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from test_flux_stills import ACCOUNT, flux, response
from tools.flux_pilot import render_preview


class FluxPilotTests(unittest.TestCase):
    def test_preview_or_quota_refusal_preserves_the_same_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / 'approved'
            bundle.mkdir()
            words = [('Optical', 0, .4), ('mouse', .5, .9), ('shell', 1, 1.4)]
            narration = 'Optical mouse shell'
            scene = dict(narration=narration, visual_query='optical mouse', visual_type='animated',
                         storyboard=[dict(first=0,last=3,phrase=narration,object='optical mouse',
                                          action='shell',framing='macro',effect='visible shell')])
            draft = dict(title='Optical mouse',description='Fixture',scenes=[scene])
            (bundle/'job.json').write_text(json.dumps(dict(id='approved-1',kind='short',topic={},draft=draft)))
            (bundle/'audio_manifest.json').write_text(json.dumps(dict(words=words,durs=[2])))
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','anullsrc','-t','2',
                            str(bundle/'narration.mp3')],check=True)
            inputs = {p.name: sha256(p.read_bytes()).hexdigest() for p in bundle.iterdir()}
            cfg = {'short': dict(width=432,height=768,font_size=28,margin_v=64,min_seconds=1,max_seconds=3)}
            credentials = dict(approved_job_sha=inputs['job.json'],account_id=ACCOUNT,token='fixture',
                               verified_at=datetime.now(timezone.utc),remaining=1700)
            im = BytesIO()
            Image.effect_noise((720,1280),55).convert('RGB').save(im,'JPEG',quality=88)
            with patch.object(flux,'FREE_ACCOUNT_SHA256',sha256(ACCOUNT.encode()).hexdigest()):
                post = Mock(return_value=response(429))
                blocked = root/'blocked'
                status = render_preview(bundle,blocked,cfg,post=post,**credentials)
                self.assertEqual((status['status'],status['reason'],status['reserved_neurons']),
                                 ('blocked','provider_http_429',105))
                self.assertFalse((blocked/'render'/'final.mp4').exists())
                self.assertTrue((blocked/'attempt-1.json').is_file())
                with self.assertRaises(FileExistsError):
                    render_preview(bundle,blocked,cfg,post=post,**credentials)
                post.assert_called_once()
                ready = root/'ready'
                post = Mock(return_value=response(200,im.getvalue()))
                status = render_preview(bundle,ready,cfg,post=post,**credentials)
                self.assertEqual((status['status'],status['reserved_neurons']),('preview_ready',105))
                post.assert_called_once()
            self.assertEqual(inputs,{p.name:sha256(p.read_bytes()).hexdigest() for p in bundle.iterdir()})
            subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(ready/status['preview']),
                            '-f','null','-'],check=True)
