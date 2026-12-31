import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from cinetic_review import cadence, CadenceError


class CineticTest(unittest.TestCase):
    def probe(self, times):
        with patch('cinetic_review.subprocess.run') as run:
            run.return_value.stdout = json.dumps({'packets': [
                {} if t is None else {'pts_time': t} for t in times]})
            return cadence('control.mp4', 25, 3)

    def test_reordered_packets(self):
        self.assertEqual(self.probe([0, .08, .04]), [0, .04, .08])

    def test_missing_duplicate_gap_and_offset(self):
        for times in ([], [0, .04], [0, None, .08], [0, .04, .04],
                      [0, .04, .12], [.04, .08, .12]):
            with self.subTest(times=times), self.assertRaises(CadenceError):
                self.probe(times)
