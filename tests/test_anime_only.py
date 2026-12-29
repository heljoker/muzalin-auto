import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_core import build


class AnimeOnlyTests(unittest.TestCase):
    def test_missing_asset_stops_before_old_graphics_or_stock(self):
        cfg = {'video_sources': {'brand_anime_only': True}}
        scenes = [{'narration': 'Zigbee wireless switch', 'visual_query': 'Zigbee switch',
                   'visual_type': 'animated'}]
        for orientation in ('portrait', 'landscape'):
            with self.subTest(orientation=orientation), tempfile.TemporaryDirectory() as temp, \
                 patch.object(build, 'find_clip') as stock, patch.object(build, 'run') as run:
                with self.assertRaisesRegex(ValueError, 'аниме-клипов для планов: 1'):
                    build.build_video(scenes, [2], Path(temp), dict(width=1080, height=1920),
                                      orientation, cfg, words=[], title='Zigbee switch')
                stock.assert_not_called()
                run.assert_not_called()
