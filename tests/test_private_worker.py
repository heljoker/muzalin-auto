import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from cryptography.fernet import InvalidToken
import private_worker as private

class PrivateWorker(unittest.TestCase):
    def test_sealed_artifacts_bound_to_run(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, ART_BRIDGE_TOKEN='fixture'):
            raw, sealed = Path(root)/'raw', Path(root)/'sealed'
            raw.mkdir()
            (raw/'result.json').write_bytes(b' unpublished script ')
            private.seal(raw,sealed,514)
            self.assertNotIn(b' unpublished script ',(sealed/'result.json.sealed').read_bytes())
            with self.assertRaises(InvalidToken):
                private.restore(sealed,515)
            private.restore(sealed,514)
            self.assertEqual((raw/'result.json').read_bytes(),(sealed/'result.json').read_bytes())

    def test_public_inputs(self):
        workflow=(Path(__file__).resolve().parents[1]/'.github/workflows/worker.yml').read_text()
        self.assertNotIn('job_json',workflow.lower())
        self.assertIn('path: sealed-output/',workflow)
