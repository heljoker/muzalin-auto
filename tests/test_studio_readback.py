import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import art_bridge as art
from catalog_transport import pack_catalog
from studio_packet import CatalogReadback


class CatalogReadbackTest(unittest.TestCase):
    def test_exact_revision_and_parts(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = b'x' * 1634770
            name = 'layer-character.png'
            (root / name).write_bytes(data)
            source = root / 'manifest.json'
            source.write_bytes(art.canonical({'files': {name: {
                'bytes': len(data), 'sha256': sha256(data).hexdigest()}}}))
            check = CatalogReadback(root, 'a' * 40)
            check.folder.mkdir()
            copy = check.folder / 'manifest.json'
            copy.write_bytes(source.read_bytes())
            with self.assertRaisesRegex(art.BridgeError, 'CHUNKING_REQUIRED'):
                check.verify(source.read_bytes())
            copy.unlink()
            check.folder.rmdir()
            pack_catalog(source, check.folder)
            manifest = (check.folder / 'manifest.json').read_bytes()
            check.verify(manifest)
            with self.assertRaisesRegex(art.BridgeError, 'MANIFEST_MISMATCH'):
                check.verify(source.read_bytes())
            part = check.folder / art.asset_part_name(name, 1)
            part.write_bytes(b'y' * art.ASSET_PART_BYTES)
            with self.assertRaisesRegex(art.BridgeError, 'HASH_MISMATCH'):
                check.verify(manifest)
            part.write_bytes(b'x')
            with self.assertRaisesRegex(art.BridgeError, 'SIZE_MISMATCH'):
                check.verify(manifest)
            part.unlink()
            with self.assertRaisesRegex(art.BridgeError, 'MISSING'):
                check.verify(manifest)
