import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import build
from video_providers import VideoAsset


class AssetIdentity(unittest.TestCase):
    def test_duplicates_by_content_and_no_signed_query(self):
        assets = [VideoAsset("https://example.test/%d?fixture=hidden" % n, "pixabay", str(n), "test") for n in range(2)]
        with tempfile.TemporaryDirectory() as d, patch.object(build, "find_clip", side_effect=assets), patch.object(
                build, "download", side_effect=lambda url, path: path.write_bytes(b"same")), patch.object(
                build, "run"), patch.object(build, "increment_usage"):
            build.build_video([{}, {}], [1, 1], Path(d), {"width": 480, "height": 854}, "portrait", {})
            raw = (Path(d) / "asset_manifest.json").read_text()
            first, second = json.loads(raw)
            self.assertNotIn("hidden", raw)
            self.assertEqual(first["sha256"], hashlib.sha256(b"same").hexdigest())
            self.assertEqual(second["fallback_reason"], "duplicate_content")
            self.assertEqual(second["provider"], "generated_graphic")
