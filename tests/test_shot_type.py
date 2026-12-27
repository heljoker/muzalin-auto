from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shot_type import append_type, select_type
from visual_style import PALETTE


class ShotTypeTests(unittest.TestCase):
    def test_uses_exact_word_boundaries_and_type_variants(self):
        words = [('Compare', 2., 2.3), ('2', 2.31, 2.5), ('frames.', 2.6, 3.2)]
        selected = select_type('emphasis', words, 2., 4.)
        self.assertEqual(selected[1], ('2', 2.31))
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'test.ass'
            append_type(path, [('emphasis',selected,4.),('sequence',selected,4.)],
                        720,1280,PALETTE)
            result = path.read_text()
        self.assertIn(r'\fscx120',result)
        self.assertIn('0:00:02.31,0:00:04.00',result)
        self.assertIn(r'\p1', result)

    def test_rejects_long_or_crowded_insert(self):
        words = [('Too',0,1), ('late',1.9,2.)]
        self.assertEqual(select_type('sequence',words,0,3), ())
        self.assertEqual(select_type('sequence',words,0,2), ())
        self.assertEqual(select_type('unlisted',words,0,2), ())
