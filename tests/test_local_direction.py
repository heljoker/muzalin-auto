"""Offline checks for editorial animation on the approved narration clock."""
import unittest
from unittest.mock import patch

from test_core import build
import motion_director as director
from semantic_motion import restore


def shot(kind, frames=60, cue=0.):
    return dict(kind=kind, frames=frames, fps=30, cue=cue, duration=frames/30)


class LocalDirectionTests(unittest.TestCase):
    def test_static_short_uses_anime_layers_without_inventing_actions(self):
        lines = ['The wheel never rotates.', 'The door stays shut.', 'A dry panel.'] * 9
        scenes = [dict(narration=line) for line in lines]
        data = dict(durs=[2]*len(lines), words=[
            (word, i*2+j*.25, i*2+j*.25+.2)
            for i, line in enumerate(lines) for j, word in enumerate(line.split())])
        with patch('llm.ask_json') as ask:
            beats = director.direct(scenes, data, {'_local_motion_only': True})
            ask.assert_not_called()
        self.assertEqual({b['kind'] for b in beats}, {'reveal', 'cutaway'})
        self.assertEqual(director.coverage(beats), 1.)
        self.assertIn('Open on her', beats[0]['art'])
        for beat in beats:
            self.assertIn('anime', beat['art'])
            self.assertIn('transparent RGBA PNG', beat['art'])
            self.assertNotIn('rig', beat)
        director.validate_bound(beats, data['words'], build.FPS)
        restore(scenes, data['durs'], (beats, list(range(len(beats)))))

    def test_insufficient_plan_preserves_spoken_motion_cue(self):
        scenes = [dict(narration='The wheel rotates.'), dict(narration='A panel.')]
        data = dict(durs=[2, 2], words=[('The', 0, .1), ('wheel', .2, .3),
                    ('rotates.', .4, .7), ('A', 2, 2.1), ('panel.', 2.2, 2.4)])
        beats = director.direct(scenes, data, {'_local_motion_only': True})
        self.assertEqual((beats[0]['kind'], beats[0]['cue']), ('spin', .4))
        self.assertEqual(beats[1]['kind'], 'cutaway')
        self.assertAlmostEqual(director.coverage(beats), .9)

    def test_manual_edits_keep_original_and_supply_layers(self):
        original = [shot('hold') for _ in range(3)]
        edits = [dict(shot=i, kind=k) for i, k in enumerate(('cutaway', 'reveal', 'explode'))]
        changed = director.apply_direction(original, edits)
        self.assertTrue(all('art' not in b for b in original))
        self.assertTrue(all('transparent RGBA PNG' in b['art'] for b in changed))

    def test_camera_does_not_count_or_reset_static_interval(self):
        self.assertEqual(director.coverage([shot('pan'), shot('zoom')]), 0.)
        sequence = [shot('spin')]*8 + [shot('hold', 30), shot('pan', 15)]
        self.assertFalse(director.needs_review(sequence + [shot('spin', cue=.5)]))
        self.assertTrue(director.needs_review(sequence + [shot('spin', cue=.54)]))

    def test_seventy_percent_is_inclusive_and_time_weighted(self):
        sequence = [shot('reveal', 70), shot('hold', 30)]
        self.assertFalse(director.needs_review(sequence))
        self.assertTrue(director.needs_review([shot('reveal', 69), shot('hold', 31)]))
