from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import build
from mechanism import append_mechanisms, mechanism_for
from rich_device import render, render_segment


class RichCutaway(unittest.TestCase):
    def test_composition_changes_without_text_cards(self):
        self.assertEqual(render(0).size, (720, 1280))
        self.assertNotEqual(render(2).tobytes(), render(8).tobytes())
        with self.assertRaises(ValueError):
            render_segment('unused.mp4',360,640,330,31)

    def test_reversed_cycle_is_outside_heating_model(self):
        self.assertIsNone(mechanism_for(dict(visual_type='infographic',mechanism='heat_pump_cycle',
            narration='In cooling mode the heat pump refrigerant absorbs heat indoors.')))

    def test_simple_inserts_end_without_shifting_next_scene(self):
        scenes = [
            dict(visual_type='animated',mechanism='belt_drive',narration='The belt makes the pulleys turn.'),
            dict(visual_type='animated',mechanism='optical_fiber',narration='Light pulses travel through the fiber core.')
        ]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'subs.ass'
            append_mechanisms(path, scenes, [7,5],360,640,build.get_palette({}))
            lines = path.read_text().splitlines()
        events = [line.split(',',3)[1:3] for line in lines]
        self.assertTrue(any(start=='0:00:07.00' for start,end in events))
        self.assertTrue(all(end<='0:00:02.75' for start,end in events if start<'0:00:07.00'))
        self.assertTrue(all(end<='0:00:09.75' for start,end in events if start>='0:00:07.00'))
        with patch.object(build,'find_clip', return_value=None) as find:
            self.assertEqual(build._search_assets(scenes,'portrait',360,{},[210,150]),
                             ([None,None],['stock_unavailable','stock_unavailable']))
            self.assertEqual(find.call_count, 2)
