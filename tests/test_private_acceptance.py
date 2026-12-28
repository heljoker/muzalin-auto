"""Private acceptance must reject publication before opening the YouTube client."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


class PrivateAcceptance(unittest.TestCase):
    def test_publish_is_blocked_before_oauth(self):
        source = Path(__file__).resolve().parents[1] / "src" / "yt.py"
        spec = importlib.util.spec_from_file_location("offline_yt", source)
        adapter = importlib.util.module_from_spec(spec)
        modules = {name: Mock() for name in (
            "google.oauth2.credentials", "googleapiclient.discovery", "googleapiclient.errors",
            "googleapiclient.http", "common",
        )}
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(adapter)
        with patch.object(adapter, "client") as client:
            with patch.dict(os.environ, MUZALIN_PRIVATE_ONLY="1"):
                with self.assertRaisesRegex(RuntimeError, "приватной приёмки"):
                    adapter.publish("fixture-id")
                client.assert_not_called()
            with patch.dict(os.environ, MUZALIN_PRIVATE_ONLY="0"):
                client.side_effect = RuntimeError("client boundary")
                with self.assertRaisesRegex(RuntimeError, "client boundary"):
                    adapter.publish("fixture-id")
                client.assert_called_once_with()
