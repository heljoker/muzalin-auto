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


class TouchscreenCutaway(unittest.TestCase):
    def test_only_mutual_capacitance_phone_scenes_select_cutaway(self):
        base = dict(visual_type='animated', mechanism='capacitive_touch')
        scene = dict(base,narration='A phone touchscreen measures mutual capacitance between electrodes.')
        self.assertEqual(mechanism_for(scene),'capacitive_touch')
        self.assertIsNone(mechanism_for(dict(base,narration='A phone measures self-capacitance on each electrode.')))
        self.assertIsNone(mechanism_for(dict(scene,visual_type='realistic')))

    def test_received_coupling_falls_then_recovers(self):
        from touch_device import coupling_indicator, render_touch, touch_amount
        self.assertEqual(touch_amount(2),0)
        self.assertLess(coupling_indicator(7),coupling_indicator(2))
        self.assertEqual(coupling_indicator(10),coupling_indicator(2))
        self.assertNotEqual(render_touch(4).tobytes(),render_touch(7).tobytes())
