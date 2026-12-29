from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

from test_core import build
import subs
import flux_stills as flux

ACCOUNT = 'a' * 32
CFG = {'flux_stills': {'enabled': True, 'daily_image_neurons': 4200},
       'video_sources': {'brand_anime_only': True}}


def jpeg(orientation):
    s = BytesIO()
    Image.new('RGB', flux.SIZES[orientation], '#273c57').save(s, 'JPEG')
    return s.getvalue()


def response(status, data=b'', mime='image/jpeg'):
    r = MagicMock(status_code=status, headers={'Content-Type': mime})
    r.__enter__.return_value = r
    r.iter_content.return_value = iter([data])
    return r


class FluxTests(unittest.TestCase):
    def allowance(self, remaining=4900, age=0):
        return flux.FreeAllowance(ACCOUNT, datetime.now(timezone.utc)-timedelta(seconds=age), remaining, True)

    def setUp(self):
        patcher = patch.object(flux, 'FREE_ACCOUNT_SHA256', sha256(ACCOUNT.encode()).hexdigest())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.reserve = Mock(return_value=True)

    def source(self, post, allowance=None):
        return flux.JobStills(CFG, account_id=ACCOUNT, token='fixture-token',
                              allowance=self.allowance() if allowance is None else allowance,
                              reserve=self.reserve, post=post)

    def test_quota_and_429_never_retry(self):
        post = Mock(return_value=response(429))
        for allowance in (self.allowance(age=360), self.allowance(1104)):
            with self.assertRaisesRegex(flux.StillUnavailable, 'unverified_free_allowance'):
                self.source(post, allowance)('scene', 'landscape')
        self.reserve.assert_not_called()
        post.assert_not_called()
        source = self.source(post)
        for _ in range(2):
            with self.assertRaisesRegex(flux.StillUnavailable, 'provider_http_429'):
                source('scene', 'landscape')
        post.assert_called_once()
        self.reserve.assert_called_once()
        self.assertEqual(self.reserve.call_args.args[2:4], (105, 4200))

    def test_wrong_account_and_wrong_dimensions_fail_closed(self):
        post = Mock(return_value=response(200, jpeg('portrait')))
        with patch.object(flux, 'FREE_ACCOUNT_SHA256', '0' * 64):
            with self.assertRaisesRegex(flux.StillUnavailable, 'account_not_pinned'):
                self.source(post)('scene', 'landscape')
        post.assert_not_called()
        with self.assertRaisesRegex(flux.StillUnavailable, 'invalid_image_response'):
            self.source(post)('scene', 'landscape')
        self.reserve.assert_called_once()
        post.assert_called_once()

    def test_job_cap_and_fixed_multipart_transport(self):
        post = Mock(side_effect=lambda *a, **k: response(200, jpeg('landscape')))
        source = self.source(post)
        for _ in range(6):
            source('scene', 'landscape')
        with self.assertRaisesRegex(flux.StillUnavailable, 'job_image_budget_exhausted'):
            source('scene', 'landscape')
        self.assertEqual(post.call_count, 6)
        self.assertEqual(sum(call.args[2] for call in self.reserve.call_args_list), 630)
        self.assertTrue(post.call_args.args[0].endswith(flux.MODEL))
        self.assertEqual(post.call_args.kwargs['files']['width'], (None, '1280'))
        self.assertEqual(post.call_args.kwargs['files']['height'], (None, '720'))
        self.assertFalse(post.call_args.kwargs['allow_redirects'])

    def test_generated_fallback_uses_real_render_and_keeps_captions_in_both_formats(self):
        for orientation, size in [('portrait',(216,384)),('landscape',(384,216))]:
            sample = os.getenv('FLUX_OFFLINE_SAMPLE') if orientation == 'portrait' else None
            payload, mime = (Path(sample).read_bytes(), 'image/png') if sample else (jpeg(orientation), 'image/jpeg')
            post = Mock(return_value=response(200, payload, mime))
            cfg = CFG
            phrase = 'Optical mouse shell'
            words = [(w, i*.5, i*.5+.4) for i,w in enumerate(phrase.split())]
            scene = dict(narration=phrase, visual_query='optical mouse', visual_type='animated',
                         storyboard=[dict(first=0,last=3,phrase=phrase,object='optical mouse',
                                          action='shell',framing='macro',effect='visible shell')])
            with tempfile.TemporaryDirectory() as tmp, patch.object(build,'increment_usage'), \
                 patch.object(build,'find_clip') as stock:
                root = Path(tmp)
                subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','anullsrc','-t','2',
                                str(root/'narration.mp3')], check=True)
                def captions(fallback):
                    subs.build_ass(words, root/'subs.ass', *size, 22, 30)
                result = build.build_video([scene],[2],root,dict(zip(('width','height'),size)),
                                           orientation,cfg,captions,words=words,title='Optical mouse',
                                           still_source=self.source(post))
                row = json.loads((root/'asset_manifest.json').read_text())[0]
                self.assertEqual(row['provider'],'cloudflare_flux')
                self.assertEqual(row['art_direction'],'brand_anime')
                self.assertEqual(row['duration'],2)
                self.assertIn('OPTICAL',(root/'subs.ass').read_text())
                subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(result),'-f','null','-'],check=True)
                stock.assert_not_called()
