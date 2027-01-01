"""Read-only local preflight: same validator as poll; no model calls or writes."""
import argparse
import json
from pathlib import Path
import sys

import art_bridge as art
import codex_smart as smart
from common import load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request', type=Path)
    parser.add_argument('review', type=Path, nargs='?')
    args = parser.parse_args()
    try:
        req = json.loads(args.request.read_text(encoding='utf-8'))
        print('request_digest:', art.digest(req))
        if args.review is None:
            return 0
        answer = json.loads(args.review.read_text(encoding='utf-8'))
        # Fetch the source via the same news_context; never call a second model.
        smart.validate(req, answer, dict(load_config(), editorial_free_route_confirmed=False))
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError, OSError) as exc:
        print('REJECT:', str(exc)[:1600], file=sys.stderr)
        return 1
    print('PASS: structural and local source checks; coordinator acceptance still required.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
