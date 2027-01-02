"""Private, read-only sample from the real order and a partial local catalog."""
import json
from pathlib import Path
import shutil
import tempfile

from local_video import LocalVideoLibrary
from remotion_visual import render
from shot_beats import verify_object_motion
from art_bridge import sha_ok, validate_unique_bases


def check_base_plan(order, hashes):
    beats = order['beats']
    if not isinstance(hashes, list) or len(hashes) != len(beats) or not all(map(sha_ok, hashes)):
        raise ValueError('CATALOG_BASE_PLAN_INVALID')
    validate_unique_bases(beats, [dict(sha256=key, motion={'caption_zone': 'bottom'})
                                  for key in hashes])


def select(beats):
    """Choose whole shots around the opening, mechanism and ending on the voice clock."""
    if not beats:
        raise ValueError('Нет планов')
    from short_visual_standard import is_v6
    if is_v6(beats):
        groups = {}
        for i,b in enumerate(beats):
            if b['kind'] == 'mechanism':
                groups.setdefault(b['background_group'],[]).append(i)
        selected = {0, *(rows[len(rows)//2] for rows in groups.values()), len(beats)-1}
        if len(beats)>1 and beats[1]['kind']=='hold':
            selected.add(1)
        if sum(beats[i]['frames']/beats[i]['fps'] for i in selected)>12:
            selected.discard(len(beats)-1)
        if sum(beats[i]['frames']/beats[i]['fps'] for i in selected)>12:
            selected.discard(1)
        return sorted(selected)
    center = next((i for i,b in enumerate(beats) if b['kind']=='mechanism'), len(beats)//2)
    selected = set()
    for start, direction in [(0,1),(center,1),(len(beats)-1,-1)]:
        seconds = 0
        for i in range(start,len(beats) if direction>0 else -1,direction):
            if i not in selected:
                selected.add(i)
                seconds += beats[i]['frames']/beats[i]['fps']
            if seconds >= 3:
                break
    while selected and sum(beats[i]['frames']/beats[i]['fps'] for i in selected)>12:
        removable = selected - {0, center, len(beats)-1}
        if not removable:
            break
        selected.remove(max(removable, key=lambda i: beats[i]['frames']))
    return sorted(selected)


def validate_sample_catalog(order, catalog):
    """Validate metadata before downloading or publishing a sample."""
    beats = order['beats']
    indices = select(beats)
    rows = catalog.get('clips') if isinstance(catalog, dict) else None
    if (not isinstance(rows, list) or catalog.get('version') != 1
            or not all(isinstance(row, dict) and type(row.get('shot')) is int for row in rows)
            or sorted(row['shot'] for row in rows) != indices):
        raise ValueError('SAMPLE_SHOTS_INVALID')
    by_shot = {row['shot']: row for row in rows}
    for i, row in by_shot.items():
        b = beats[i]
        if not LocalVideoLibrary._valid(row):
            raise ValueError(f'SAMPLE_CLIP_SCHEMA_INVALID: shot {i}; MP4 file and sha256 belong at row level')
        motion = row.get('motion')
        if (row['orientation'] != order['binding']['orientation'] or row.get('style') != 'brand_anime'
                or not isinstance(motion, dict) or motion.get('subject') != b['subject']
                or motion.get('kind') != b['kind'] or motion.get('caption_zone') not in b['caption_zones']):
            raise ValueError(f'SAMPLE_MOTION_INVALID: shot {i}')
        if b['kind'] not in ('hold', 'mechanism') and (
                not isinstance(motion.get('file'), str) or not motion['file'].endswith('.png')
                or not sha_ok(motion.get('sha256'))):
            raise ValueError(f'SAMPLE_LAYER_SCHEMA_INVALID: shot {i}')
    if len({r['id'] for r in rows}) != len(rows):
        raise ValueError('SAMPLE_ID_DUPLICATE')
    validate_unique_bases([beats[i] for i in indices], [by_shot[i] for i in indices])
    return indices


def preview(order, catalog, target=None):
    beats = order['beats']
    orientation = order['binding']['orientation']
    size = (540,960) if orientation=='portrait' else (960,540)
    fps = beats[0]['fps']
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        indices = validate_sample_catalog(order, json.loads((catalog/'clips.json').read_bytes()))
        library = LocalVideoLibrary(catalog, root)
        rows = {r['shot']: r for r in library.clips}
        if len(rows) != len(library.clips):
            raise ValueError('Повтор плана')
        clips, counts, motions = [], [], []
        if any(i not in rows for i in indices):
            raise ValueError('Отсутствует контрольный план')
        validate_unique_bases([beats[i] for i in indices], [rows[i] for i in indices])
        for i in indices:
            b, row = beats[i], rows.get(i)
            if (not row or row.get('orientation') != orientation or row.get('style') != 'brand_anime'
                    or b['fps'] != fps or row['motion']['caption_zone'] not in b['caption_zones']):
                raise ValueError(f'Отсутствует или не подходит контрольный план {i}')
            clips.append(library._stage(row, required_duration=b['duration']))
            counts.append(b['frames'])
            m = library._motion(row, b)
            # This sample has gaps. Use the original rig offset but reserve the full
            # continuous float-switch QA for the final uncropped render.
            if m['kind']=='reveal':
                m['variant'] = i%4
            motions.append(m)
        if target is None:
            return
        render(root, clips, counts, *size, fps, [True]*len(counts), motions=motions)
        if not any((m.get('rig') or {}).get('type')=='float_switch' for m in motions):
            verify_object_motion(root/'silent.mp4', motions, counts, fps)
        shutil.copyfile(root/'silent.mp4', target)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('order', type=Path)
    parser.add_argument('--catalog', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--check-only', action='store_true', help='Validate metadata, exact bytes and durations without rendering')
    parser.add_argument('--base-plan', type=Path, help='Ordered array of proposed MP4 SHA-256 values')
    args = parser.parse_args()
    order = json.loads(args.order.read_text(encoding='utf-8'))
    if args.base_plan:
        check_base_plan(order, json.loads(args.base_plan.read_bytes()))
    if args.check_only:
        if not args.catalog or args.output:
            parser.error('--check-only requires --catalog and no --output')
        preview(order, args.catalog)
        print('SAMPLE_PREFLIGHT_PASS')
    elif args.catalog is None and args.output is None:
        print(json.dumps(select(order['beats'])))
    elif args.catalog and args.output and not args.output.exists() and args.output.suffix == '.mp4':
        preview(order, args.catalog, args.output)
    else:
        parser.error('Supply --catalog and a new --output .mp4 together')
