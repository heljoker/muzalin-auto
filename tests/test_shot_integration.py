import unittest

from build import _portrait_shots


class PortraitShotTests(unittest.TestCase):
    def test_global_timeline_rebases_second_scene(self):
        first = {'narration': 'Intro'}
        second = dict(narration='Flash. Capture.', storyboard=[
            dict(first=0, last=1, phrase='Flash.', object='LED',
                 action='flash', framing='macro', effect='lit desk'),
            dict(first=1, last=2, phrase='Capture.', object='sensor',
                 action='capture', framing='macro', effect='focused light')])
        cuts, lengths, parents = _portrait_shots([first, second], [2., 4.],
            [('Intro', .1, 1.), ('Flash.', 2., 3.), ('Capture.', 4., 5.)])
        self.assertEqual(parents, [0, 1, 1])
        self.assertEqual(lengths, [2., 2., 2.])
        self.assertEqual(cuts[2]['visual_query'], 'sensor capture')
        self.assertEqual(cuts[0], first)
