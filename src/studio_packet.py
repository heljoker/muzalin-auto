"""Offline v5 packet builder. Never infer actor approvals or fabricate checks."""
import json
from hashlib import sha256
from pathlib import Path
import art_bridge as art


def direction(request, decision):
    from codex_smart import proof
    from motion_director import apply_direction
    proof(decision, request['binding']['smart']['motion'], 'Codex')
    apply_direction(request['beats'], art.direction_edits(decision, True), physical=True)
    return dict(decision, plan_digest=art.digest(request))


def receipt(request, manifest_bytes, commit, layers, quality):
    """Bind two explicit reviews to the exact manifest and immutable catalog revision."""
    binding = request['binding']
    if not art.sha_ok(commit, art.COMMIT):
        raise ValueError('CATALOG_REVISION_INVALID')
    fields = dict(request_digest=art.digest(request),catalog_sha256=sha256(manifest_bytes).hexdigest())
    for record in (layers,quality):
        if any(record.get(k) != v for k,v in fields.items()):
            raise ValueError('REVIEW_VERSION_MISMATCH')
    if binding.get('motion_version',0) >= 5:
        if not layers.get('review_id') or not quality.get('review_id') or layers['review_id']==quality['review_id']:
            raise ValueError('INDEPENDENT_REVIEW_REQUIRED')
    result = dict(fields, approved=True, commit=commit, layers=layers, quality=quality)
    art.Bridge._verify_visual_review(binding, result)
    art.validate_manifest(json.loads(manifest_bytes), request, fields['request_digest'])
    return result


class CatalogReadback(art.Bridge):
    """Reuse the coordinator's byte checks against a fresh GitHub download."""

    def __init__(self, root, commit):
        if not art.sha_ok(commit, art.COMMIT):
            raise ValueError('CATALOG_REVISION_INVALID')
        self.root = Path(root)
        self.folder = self.root / commit
        self.requests = {}

    def _call(self, name, limit, **kwargs):
        if name.startswith('/contents/queue/'):
            name = name.rsplit('/', 1)[1]
        revision = kwargs.get('ref') or self.folder.name
        if not art.sha_ok(revision, art.COMMIT):
            raise ValueError('CATALOG_REVISION_INVALID')
        directory = self.root / revision
        path = directory / name
        if directory.is_symlink() or not path.is_file() or path.is_symlink():
            raise art.BridgeError('CATALOG_ASSET_MISSING: ' + name)
        with path.open('rb') as stream:
            return stream.read(limit + 1)

    def cancelled(self, ref):
        # Cancellation must also be checked live by the producer before posting the receipt.
        return False

    def request(self, key):
        if key in self.requests:
            return self.requests[key]
        if not art.sha_ok(key):
            raise ValueError('CATALOG_REVISION_INVALID')
        path = self.root / 'requests' / (key + '.json')
        if path.is_symlink() or not path.is_file() or path.stat().st_size > art.CONTROL_BYTES:
            raise art.BridgeError('CATALOG_PARENT_REQUEST_MISSING')
        return json.loads(path.read_bytes())

    def verify_receipt(self, request, manifest_bytes, result, *, binary=False):
        self.verify(manifest_bytes, binary=binary)
        binding = request['binding']
        key = art.digest(binding)
        self.requests[key] = request
        ref = {field: binding[field] for field in ('job_id', 'draft_id', 'voice_run_id')}
        ref.update(key=key, digest=art.digest(request))
        orientation = binding['orientation']
        original, rows, patches = self._catalog_chain(
            ref, result, binding['voice_sha256'], binding['timing_sha256'], orientation)
        self.verify_media(rows, orientation, original.get('motion_version'), patches)

    def verify(self, manifest_bytes, *, binary=False):
        if self._call('manifest.json', art.CONTROL_BYTES) != manifest_bytes:
            raise art.BridgeError('CATALOG_MANIFEST_MISMATCH')
        for name, metadata in json.loads(manifest_bytes)['files'].items():
            if not art.NAME.fullmatch(name):
                raise art.BridgeError('CATALOG_SCHEMA_INVALID')
            if not binary and metadata['bytes'] > art.ASSET_PART_BYTES and 'parts' not in metadata:
                raise art.BridgeError(f'{name}: CATALOG_CHUNKING_REQUIRED (run catalog_transport.py)')
            try:
                self._verified_asset('', self.folder.name, name, metadata)
            except art.BridgeError as error:
                raise art.BridgeError(f'{name}: {error}') from error


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('decision',type=Path)
    parser.add_argument('--catalog',type=Path)
    parser.add_argument('--commit')
    parser.add_argument('--quality',type=Path)
    parser.add_argument('--readback', type=Path, default=Path('readback'),
                        help='Directory containing COMMIT/ downloaded from the private catalog')
    parser.add_argument('--binary-upload', action='store_true',
                        help='Allow large unchunked assets only for direct binary transfers')
    args = parser.parse_args()
    load = lambda path: json.loads(path.read_bytes())
    request, decision = load(args.request), load(args.decision)
    if args.catalog and args.commit and args.quality:
        manifest = args.catalog.read_bytes()
        result = receipt(request,manifest,args.commit,decision,load(args.quality))
        CatalogReadback(args.readback, args.commit).verify_receipt(
            request, manifest, result, binary=args.binary_upload)
    elif not (args.catalog or args.commit or args.quality):
        result = direction(request,decision)
    else:
        parser.error('Supply --catalog, --commit and --quality together')
    print(art.canonical(result).decode())
