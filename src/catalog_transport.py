"""Lossless chunking for private catalog upload through text-limited tools.

Run: python src/catalog_transport.py catalog/manifest.json --out upload
Upload *only* files from upload/ to catalog/ in the private bridge, then bind
reviews and receipt to the exact uploaded manifest and immutable Git revision.
"""
import argparse
import json
from pathlib import Path
from hashlib import sha256

from art_bridge import ASSET_PART_BYTES, MAX_ASSET_BYTES, MAX_TOTAL_BYTES, NAME, canonical, asset_part_name


def pack_catalog(manifest_path, output):
    manifest_path, output = Path(manifest_path), Path(output)
    manifest = json.loads(manifest_path.read_bytes())
    files = manifest['files']
    if not isinstance(files, dict) or not files:
        raise ValueError('CATALOG_SCHEMA_INVALID')
    output.mkdir(parents=True, exist_ok=False)
    total = 0
    for name, metadata in files.items():
        limit = 4 * 1024**2 if name.endswith('.png') else MAX_ASSET_BYTES
        size = metadata['bytes']
        if (not NAME.fullmatch(name) or type(size) is not int or not 0 < size <= limit
                or 'parts' in metadata):
            raise ValueError('CATALOG_SCHEMA_INVALID')
        total += size
        if total > MAX_TOTAL_BYTES:
            raise ValueError('CATALOG_SCHEMA_INVALID')
        source = manifest_path.parent / name
        if source.stat().st_size != size:
            raise ValueError('CATALOG_ASSET_SIZE_MISMATCH')
        data = source.read_bytes()
        if sha256(data).hexdigest() != metadata['sha256']:
            raise ValueError('CATALOG_ASSET_HASH_MISMATCH')
        if size <= ASSET_PART_BYTES:
            (output / name).write_bytes(data)
            continue
        metadata['parts'] = []
        for i, offset in enumerate(range(0, size, ASSET_PART_BYTES)):
            part = data[offset:offset + ASSET_PART_BYTES]
            (output / asset_part_name(name, i)).write_bytes(part)
            metadata['parts'].append(dict(bytes=len(part), sha256=sha256(part).hexdigest()))
    (output / 'manifest.json').write_bytes(canonical(manifest))
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    pack_catalog(args.manifest, args.out)
