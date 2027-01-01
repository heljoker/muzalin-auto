"""Offline measurement of real poll handlers with controlled Git and Telegram substitutes."""
import argparse
import json
import math
import os
from pathlib import Path
from statistics import median
import sys
from time import monotonic, sleep
from types import ModuleType
from unittest.mock import patch


def summary(values):
    ordered = sorted(values)
    return dict(n=len(values), p50=round(median(values), 3),
                p95=round(ordered[math.ceil(.95 * len(values)) - 1], 3),
                max=round(max(values), 3))


def telegram(poll, count, git_delay, api_delay, batch_size):
    state = dict(queue=[], proposal=dict(id='fixture', kind='short', topics=[{'title': 'Test'}],
                                        selected=[], resolved=[]))
    counts = dict(ack=0, reply=0, persist=0)
    ack, reply, total = [], [], []
    received = 0

    def record(name, target):
        sleep(api_delay)
        counts[name] += 1
        target.append((monotonic() - received) * 1000)

    def persist(_):
        counts['persist'] += 1
        sleep(git_delay)
        return True

    with patch.object(poll, 'env', return_value='42'), patch.dict(os.environ, TELEGRAM_OWNER_ID=''), \
         patch.object(poll, 'save_state'), patch.object(poll.common, 'persist', side_effect=persist), \
         patch.object(poll.tg, 'answer_callback', side_effect=lambda *_: record('ack', ack)), \
         patch.object(poll.tg, 'call', side_effect=lambda *_a, **_k: record('reply', reply)), \
         patch.object(poll.tg, 'send', side_effect=AssertionError('Unexpected message')):
        for number in range(count):
            sender = {'id': 42}
            event = {'update_id': number, 'callback_query': {
                'id': f'c{number}', 'from': sender, 'data': 'toggle:fixture:0',
                'message': {'message_id': 8, 'from': sender, 'chat': {'id': 42}},
            }}
            if number % batch_size == 0:
                received = monotonic()
            poll.consume_update(event, {}, state)
            total.append((monotonic() - received) * 1000)
    assert len(ack) == len(reply) == count and state['tg_offset'] == count
    return dict(ack_ms=summary(ack), visible_ms=summary(reply), handler_ms=summary(total), calls=counts)


def background(poll, count, poll_delay):
    samples, reads = [], 0
    for _ in range(count):
        observed = []

        def read(_offset, _timeout):
            nonlocal reads
            reads += 1
            sleep(poll_delay)
            return []

        def art_tick(_cfg, _state, task, pool):
            if observed:
                return None
            if not task:
                def finish():
                    sleep(poll_delay / 4)
                    return monotonic()
                return 'fixture', pool.submit(finish), 0
            if task[1].done():
                observed.append((monotonic() - task[1].result()) * 1000)
                return None
            return task

        with patch.dict(os.environ, POLL_MINUTES=str(poll_delay * 2.1 / 60)), \
             patch.object(poll, 'load_config', return_value={}), patch.object(poll, 'load_state', return_value={}), \
             patch.object(poll, 'save_state'), patch.object(poll.common, 'persist'), \
             patch.object(poll.common, 'code_fingerprint', return_value='test'), \
             patch.object(poll, '_tick_art', side_effect=art_tick), \
             patch.object(poll, '_tick_topics', return_value=None), patch.object(poll, '_schedule_topics'), \
             patch.object(poll, '_resume_current'), patch.object(poll, '_notify_queue_finished'), \
             patch.object(poll.tg, 'get_updates', side_effect=read), patch.object(poll.tg, 'send_menu'):
            poll.main()
        assert len(observed) == 1
        samples.extend(observed)
    return dict(ready_ms=summary(samples), read_calls=reads)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--count', type=int, default=100)
    parser.add_argument('--background-count', type=int, default=12)
    parser.add_argument('--git-delay', type=float, default=.12)
    parser.add_argument('--api-delay', type=float, default=.015)
    parser.add_argument('--poll-delay', type=float, default=.2)
    parser.add_argument('--batch-size', type=int, default=1)
    args = parser.parse_args()
    if min(args.count, args.background_count, args.batch_size) < 1:
        parser.error('Counts and batch size must be positive')
    sys.path.insert(0, str(args.source.resolve() / 'src'))
    try:
        import PIL
    except ImportError:
        # The base revision imports Pillow at module load. Neither benchmark
        # exercises an image path, and the shim cannot decode images.
        pil = ModuleType('PIL')
        pil.Image = None
        sys.modules['PIL'] = pil
    import poll
    if hasattr(poll, 'observability'):
        poll.observability.emit = lambda *_a, **_k: None
    case = dict(events=telegram(poll, args.count, args.git_delay, args.api_delay, args.batch_size),
                background=background(poll, args.background_count, args.poll_delay))
    print(json.dumps(case, ensure_ascii=False))
