from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from scene_diagrams import append_diagrams, diagram_spec
from visual_style import PALETTE


class SceneDiagrams(unittest.TestCase):
    def test_only_safe_complete_distinct_labels(self):
        good = {'mode':'flow','heading':'Heat route','labels':['Air','Coil','Room']}
        self.assertEqual(diagram_spec({'diagram':good, 'narration':'Air from the coil heats the room.'}), ('flow', 'Heat route', good['labels']))
        for bad in ({'mode':[]}, {'labels':['Air','Air','Room']}, {'heading':r'{\pos(0,0)}'},
                    {'labels':['Air','Coil']}, {'heading':'X'*26}, {'heading':None}):
            self.assertIsNone(diagram_spec({'diagram':dict(good,**bad), 'narration':'Air from the coil heats the room.'}))
        self.assertIsNone(diagram_spec({}))
        self.assertIsNone(diagram_spec({'diagram':good,'narration':'Solar cells produce electricity.'}))
        self.assertIsNone(diagram_spec({'diagram':good,'narration':'Air, coil and room.',
                                        'visual_query':'Solar panels'}))

    def test_overlay_is_timed_and_preserves_caption_events(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'subs.ass'
            original = 'Dialogue: 0,0:00:00.00,0:00:01.00,Main,,0,0,0,,Narration\n'
            path.write_text(original)
            append_diagrams(path,{1:('flow','How heat moves',['Air','Coil','Room'])},[5,5,5],540,960,PALETTE)
            out = path.read_text()
            self.assertTrue(out.startswith(original))
            self.assertIn('Dialogue: 0,0:00:05.00,0:00:10.00',out)
            self.assertIn('Room',out)
            self.assertIn('How heat moves', out)
            self.assertTrue(all(line.split(',')[2]=='0:00:10.00' for line in out.splitlines()[1:]))
