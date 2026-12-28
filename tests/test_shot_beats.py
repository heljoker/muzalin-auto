import unittest
from shot_beats import ShotAssets, plan

WORDS = [('LED', .1, .4), ('glows.', .5, 1.5), ('Sensor', 2., 2.5), ('samples.', 2.6, 3.2)]
STORY = [
    dict(first=0, last=2, phrase='LED glows', object='LED', action='light the desk',
         framing='macro', effect='lit texture'),
    dict(first=2, last=4, phrase='Sensor samples', object='sensor', action='capture the texture',
         framing='cutaway', effect='a focused image')
]


class ShotBeatTests(unittest.TestCase):
    def test_coverage_and_prompts(self):
        a, b = plan(WORDS, 4., STORY)
        self.assertEqual((a['start'], a['end'], b['start'], b['end']), (0, 2, 2, 4))
        self.assertIn('macro of LED', a['prompt'])

    def test_corrupt_span_falls_back(self):
        self.assertEqual(plan(WORDS, 4., [STORY[0], dict(STORY[1], first=1)]),
                         plan(WORDS, 4., None))

    def test_no_fake_split_or_timing(self):
        self.assertEqual(len(plan([('single', .2, 4.)], 5., None)), 1)
        self.assertEqual(plan([('bad', 3., 2.)], 4., STORY)[0]['phrase'], '')

    def test_duplicate_asset(self):
        assets = ShotAssets()
        self.assertTrue(assets.claim('source:1', b'asset'))
        self.assertFalse(assets.claim('source:2', b'asset'))
        self.assertFalse(assets.claim('source:1', b'other'))
