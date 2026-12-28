import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import pipeline


class PortableMedia(unittest.TestCase):
    @patch.object(sys, "platform", "darwin")
    @patch("pipeline.subprocess.run", side_effect=FileNotFoundError)
    @patch("pipeline.shutil.which", return_value="/usr/bin/tool")
    def test_mac_missing_font_never_installs(self, which, run):
        with patch.object(Path, "is_file", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "DejaVu"):
                pipeline.ensure_ffmpeg()
        self.assertEqual([call.args[0][0] for call in run.call_args_list], ["fc-list"])

    @patch.object(sys, "platform", "darwin")
    @patch("pipeline.subprocess.run")
    @patch("pipeline.shutil.which", return_value="/usr/bin/tool")
    def test_mac_user_font_without_fontconfig(self, which, run):
        with tempfile.TemporaryDirectory() as home, patch.object(Path, "home", return_value=Path(home)):
            font = Path(home) / "Library/Fonts/DejaVuSans-Bold.ttf"
            font.parent.mkdir(parents=True)
            font.touch()
            pipeline.ensure_ffmpeg()
        run.assert_not_called()

    def test_render_loads_only_selected_font(self):
        with tempfile.TemporaryDirectory(prefix="work space ") as tmp:
            root = Path(tmp)
            font = root / "DejaVuSans-Bold.ttf"
            font.touch()
            with patch.object(pipeline.build, "mac_font", return_value=font):
                with pipeline.build.caption_filter(root) as vf:
                    directory = root / vf.split(":fontsdir=")[1]
                    self.assertTrue((directory / font.name).samefile(font))
                    self.assertEqual(len(list(directory.iterdir())), 1)
                self.assertFalse(directory.exists())
            self.assertTrue(font.exists())
