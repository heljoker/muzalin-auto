"""Offline regression tests for per-shot repair of the private storyboard."""
import unittest
from unittest.mock import patch

from test_core import build
import semantic_motion as motion


class MotionRepairTests(unittest.TestCase):
    lines = ['The red rotor spins quickly.', 'If the water rises too high, it lifts the float.',
             'The valve closes.']
    rotor = dict(i=0, subject='red rotor', action='spins', kind='spin')
    water = dict(i=1, subject='water', action='rises', kind='move_up')
    valve = dict(i=2, subject='valve', action='closes', kind='close')

    def test_partial_plan_repairs_only_rejected_indices_in_context(self):
        bad = dict(self.water, kind='transfer')
        replies = [{'shots': [self.rotor, bad, self.valve]},
                   {'shots': [dict(self.rotor, kind='hold'), self.water]}]
        with patch.object(motion.llm, 'ask_json', side_effect=replies) as ask:
            rows, unavailable = motion._plan_batch(self.lines, {}, True)
        self.assertFalse(unavailable)
        self.assertEqual(rows, [self.rotor, self.water, self.valve])
        self.assertEqual(ask.call_count, 2)
        self.assertTrue(ask.call_args_list[0].kwargs['check'](replies[0]))
        prompt = ask.call_args.args[0]
        self.assertIn('transfer_cue', prompt)
        self.assertIn('"i": 1', prompt)
        self.assertNotIn('"i": 0', prompt)
        self.assertIn(self.lines[0], prompt)
        self.assertIn(self.lines[2], prompt)

    def test_two_repairs_then_only_pending_rows_are_rebuilt(self):
        bad = dict(self.water, kind='transfer')
        replies = [{'shots': [self.rotor, bad, self.valve, self.valve]},
                   {'shots': [self.valve, bad]}, {'shots': [dict(bad, i=True)]}]
        with patch.object(motion.llm, 'ask_json', side_effect=replies) as ask, \
             patch.object(motion, '_literal_plan', wraps=motion._literal_plan) as fallback:
            rows, unavailable = motion._plan_batch(self.lines, {}, True)
        self.assertFalse(unavailable)
        self.assertEqual(rows, [self.rotor, self.water, self.valve])
        self.assertEqual(ask.call_count, 3)
        self.assertIn('duplicate_index', ask.call_args_list[1].args[0])
        self.assertNotIn('"i": 2', ask.call_args.args[0])
        fallback.assert_called_once_with([self.lines[1]])

    def test_missing_provider_stops_retries_without_losing_good_rows(self):
        with patch.object(motion.llm, 'ask_json', side_effect=[
                {'shots': [self.rotor]}, RuntimeError('unavailable')]) as ask:
            rows, unavailable = motion._plan_batch(self.lines, {}, True)
        self.assertTrue(unavailable)
        self.assertEqual(rows, [self.rotor, self.water, self.valve])
        self.assertEqual(ask.call_count, 2)

    def test_supported_motion_and_negated_states(self):
        lines = ['The float rises.', 'The rod descends.', 'The slider moves left.',
                 'The panel slides right.', 'The gate opens.', 'The valve closes and the water stops flowing.',
                 'The lever pivots.', 'It lifts the float.']
        rows = motion._literal_plan(lines)['shots']
        self.assertEqual([r['kind'] for r in rows], [
            'move_up', 'move_down', 'move_left', 'move_right', 'open', 'close', 'pivot', 'move_up'])
        self.assertEqual(rows[-1]['subject'], 'float')
        static = ['If the valve might close.', 'The valve does not close.', 'If the price rises.',
                  'The valve is open.', 'The switch stays open.', 'The valve will never close.',
                  'The motor stops spinning.', 'The piston cannot move down.', 'The water stops flowing.']
        self.assertTrue(all(r['kind'] == 'hold' for r in motion._literal_plan(static)['shots']))
        self.assertTrue(motion._row_error(dict(self.water, kind='transfer', action='flowing'),
                                          'The water stops flowing.'))
        self.assertTrue(motion._row_error(dict(self.valve, action='close'), 'The valve cannot close.'))

    def test_local_template_does_not_consume_a_model_or_change_timing(self):
        words = [('If', .1, .2), ('water', .25, .6), ('rises', .7, .85)]
        with patch.object(motion.llm, 'ask_json', side_effect=AssertionError('unexpected model call')):
            beats = motion.serialize([{}], [2], words, {'_local_motion_only': True}, private=True)
        self.assertEqual(len(beats), 1)
        self.assertEqual(beats[0]['kind'], 'move_up')
        self.assertEqual(beats[0]['cue'], .7)
        self.assertEqual(beats[0]['frames'], 2 * build.FPS)

    def test_rig_only_in_bound_plan(self):
        self.assertNotIn('mechanism', motion.KINDS)
        beat = dict(self.rotor, kind='mechanism', fps=build.FPS, frames=build.FPS * 2,
                    parent=0, duration=2, cue=0)
        scenes = [dict(narration=self.lines[0])]
        with self.assertRaises(ValueError):
            motion.restore(scenes, [2], ([beat], ['background']))
        for kind in ('cutaway', 'explode', 'reveal'):
            self.assertNotIn(kind, motion.KINDS)
            shots, _, _ = motion.restore(scenes, [2], ([dict(beat, kind=kind)], ['background']))
            self.assertEqual(shots[0]['_motion_request']['kind'], kind)
        beat['rig'] = {'type': 'float_switch', 'offset': 0}
        shots, _, _ = motion.restore(scenes, [2], ([beat], ['background']))
        self.assertEqual(shots[0]['_motion_request']['rig'], beat['rig'])
