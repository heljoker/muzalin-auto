from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import build
import footage
import subs


class VisualRelevance(unittest.TestCase):
    def test_pixabay_prefers_matching_tags_and_rejects_unrelated(self):
        def hit(id, tags):
            return dict(id=id, tags=tags, videos={'medium': {'url':str(id), 'width':1080, 'height':1920}})
        rooftop = hit(1, 'rain, roof, residential')
        partial = hit(2, 'pump, water, well')
        relevant = hit(3, 'heat pumps, appliance, cooling')
        with patch.object(footage, 'increment_usage'), patch.object(footage, '_cached_hits',
                return_value=[rooftop, partial, relevant]) as search:
            self.assertEqual(footage.find_clip('heat pump', 'portrait', 1080, set()).asset_id,'3')
            search.return_value = [rooftop, partial]
            self.assertIsNone(footage.find_clip('heat pump', 'portrait', 1080, set()))

    def test_infographic_and_unanchored_search_skip_stock(self):
        scenes = [dict(visual_type='infographic', visual_query='heat pump', narration='A heat pump moves heat.'),
                  dict(visual_query='forest landscape', narration='The coil carries refrigerant.')]
        with patch.object(build,'find_clip') as stock:
            self.assertEqual(build._search_assets(scenes,'portrait',540,{'thematic_diagrams':True}),
                             ([None, None], ['infographic', 'query_not_anchored']))
            stock.assert_not_called()

    def test_one_vertical_pulse_preserves_caption_boundaries(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/'subs.ass'
            args = ([(w, a, b) for w, a, b in [('Heat',0,.35),('pump',.36,.65),('coil',.66,1)]],
                    p,540,960,37,250)
            subs.build_ass(*args,keywords=['heat','pump'])
            original = next(x for x in p.read_text().splitlines() if x.startswith('Dialogue:'))
            subs.build_ass(*args,keywords=['heat','pump'],keyword_pulse=True)
            updated = next(x for x in p.read_text().splitlines() if x.startswith('Dialogue:'))
            self.assertEqual(original.split(',')[1:3],updated.split(',')[1:3])
            self.assertTrue(updated.startswith('Dialogue: 1,'))
            self.assertEqual(updated.count(r'\fscy115'),1)
            self.assertIn(r'\t(110,220,1.4,\fscy100)',updated)
            self.assertNotIn(r'\fscx',updated)
