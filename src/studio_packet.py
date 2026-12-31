"""Offline v5 packet builder. Never infer actor approvals or fabricate checks."""
import json
from hashlib import sha256
from pathlib import Path
import art_bridge as art


def direction(request, decision):
    from codex_smart import proof
    from motion_director import apply_direction
    proof(decision, request['binding']['smart']['motion'], 'Codex')
    apply_direction(request['beats'], decision['edits'], physical=True)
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


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('decision',type=Path)
    parser.add_argument('--catalog',type=Path)
    parser.add_argument('--commit')
    parser.add_argument('--quality',type=Path)
    args = parser.parse_args()
    load = lambda path: json.loads(path.read_bytes())
    request, decision = load(args.request), load(args.decision)
    if args.catalog and args.commit and args.quality:
        result = receipt(request,args.catalog.read_bytes(),args.commit,decision,load(args.quality))
    elif not (args.catalog or args.commit or args.quality):
        result = direction(request,decision)
    else:
        parser.error('Supply --catalog, --commit and --quality together')
    print(art.canonical(result).decode())
