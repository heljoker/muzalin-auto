import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import subs


class KineticReadabilityTests(unittest.TestCase):
    def test_short_clauses_stay_readable_and_focus_uses_word_onset(self):
        words = [('Wait,', .10, .22), ('the', .23, .36), ('rotor', .37, .61),
                 ('slows.', .62, .83), ('Now.', 1.24, 1.39)]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'captions.ass'
            subs.build_ass(words, path, 1080, 1920, 72, 100, group=4, keywords=['rotor'],
                           keyword_pulse=True, motion_captions=[(1, 'bottom', 'rotor'), (1, 'top', 'now')])
            events = [line for line in path.read_text().splitlines() if line.startswith('Dialogue:')]
        self.assertEqual(len(events), 2)
        self.assertIn('WAIT,', events[0])
        self.assertIn('ROTOR', events[0])
        self.assertIn('SLOWS.', events[0])
        start = events[0].split(',')[1]
        onset = 370 - round(float(start.split(':')[-1]) * 1000)
        self.assertRegex(events[0], rf'\\t\({onset},\d+,0.7,\\fscy115\)')
        self.assertRegex(events[0], r'\\an2\\move\(\d+,\d+,4\d\d,14\d\d,')
        self.assertRegex(events[1], r'\\an8\\move\(\d+,\d+,4\d\d,2\d\d,')
        self.assertEqual(events[0].split(',')[2], '0:00:01.00')

    def test_fast_four_word_clause_does_not_leave_one_word_at_the_end(self):
        words = [(word, i * .15, (i + 1) * .15)
                 for i, word in enumerate(('Water', 'leaves', 'warm', 'cloth.'))]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'captions.ass'
            subs.build_ass(words, path, 1080, 1920, 72, 560, keyword_pulse=True)
            events = [line for line in path.read_text().splitlines() if line.startswith('Dialogue:')]
        self.assertEqual(len(events), 2)
        self.assertIn('LEAVES', events[0])
        self.assertIn('WARM', events[1])
        self.assertIn('CLOTH.', events[1])
