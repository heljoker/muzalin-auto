"""Read report through the authorized Telegram message handler using saved-job fixtures."""
import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / 'src'
UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 28, 12, tzinfo=UTC)


def load(name):
    spec = importlib.util.spec_from_file_location(name, SRC / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[name] = module
    return module


def kept(video_id, kind='short', **overrides):
    return dict(dict(video_id=video_id, kind=kind, status='completed', publication_decision='kept_private',
                     completed_at=NOW.timestamp()-120, private_decision_at=NOW.timestamp()-120), **overrides)


def scheduled(video_id, offset_days, kind='short', **overrides):
    stamp = (NOW + dt.timedelta(days=offset_days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    return dict(dict(video_id=video_id, kind=kind, status='completed', claims_for=video_id,
                     publication_decision='scheduled', completed_at=NOW.timestamp()-4*86400,
                     schedule_intent={'phase': 'scheduled', 'video_id': video_id, 'nonce': 'd' * 12,
                                      'publish_at': stamp}), **overrides)


class BufferReport(unittest.TestCase):
    def setUp(self):
        deps = {n: Mock() for n in (
            'common llm long_form pipeline send_topics topic_task tg requests yt youtube_schedule'
        ).split()}
        deps['common'].NL = '\n'
        deps['common'].env.return_value = '42'
        self.common, self.tg, self.yt = (deps[k] for k in ('common', 'tg', 'yt'))
        with patch.dict(sys.modules, deps):
            self.report = load('buffer_report')
            load('shot_beats')
            self.poll = load('poll')
        env = patch.dict(os.environ, TELEGRAM_OWNER_ID='')
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.poll._dispatch_pool.shutdown)

    def send(self, text, state, owner=42):
        as_before = json.dumps(state, sort_keys=True)
        handler = self.report.format_buffer
        with patch.object(self.poll, 'format_buffer', side_effect=lambda data, days: handler(data, days, NOW)):
            self.poll.handle({'message': {'text': text, 'from': {'id': owner}, 'chat': {'id': 42}}}, {}, state)
        self.assertEqual(as_before, json.dumps(state, sort_keys=True))
        self.common.persist.assert_not_called()
        self.poll.save_state.assert_not_called()
        self.assertFalse(self.yt.method_calls)
        return self.tg.send.call_args.args[0] if self.tg.send.called else ''

    def test_ranges_and_rolling_long_targets(self):
        state = {'completed': [scheduled('within00001', 6, 'long'),
                                scheduled('nextwk00001', 7, 'long'),
                                scheduled('within00002', 13, 'short'),
                                scheduled('outside0001', 14, 'short')]}
        first = self.send('/buffer', state)
        self.assertIn('Цель: Shorts 21 · Long 2', first)
        self.assertIn('Не назначено в календаре: Shorts 21 · Long 1', first)
        self.assertIn('28.12–03.01', first)
        self.assertIn('будущее вне окна: 3', first)
        second = self.send('/buffer 14', state)
        self.assertIn('Цель: Shorts 42 · Long 4', second)
        self.assertIn('Не назначено в календаре: Shorts 41 · Long 2', second)
        self.assertIn('04.01–10.01', second)
        self.assertIn('будущее вне окна: 1', second)

    def test_unique_reserve_and_unresolved_receipts(self):
        one = kept('sameclip001')
        archived = dict(one, private_decision_at=NOW.timestamp()-240)
        wrong = scheduled('fake0000001', 1)
        wrong['schedule_intent']['video_id'] = 'other000001'
        state = {
            'current': {'video_id': 'review00001', 'kind': 'short', 'status': 'await_ready'},
            'completed': [one, kept('badformat01', 'unknown'), kept('badreceipt1', private_decision_at=None),
                          scheduled('elapsed0001', -1), wrong, kept('longclip001', 'long')],
            'legacy_jobs': [archived, dict(kept('oldstop0001'), status='stopped_by_user'),
                            dict(scheduled('pending0001', 1), schedule_intent={'phase': 'sending'})],
        }
        report = self.send('/buffer 7', state)
        self.assertIn('Приватный запас: Shorts 1 · Long 1', report)
        self.assertIn('Дефицит с учётом запаса: Shorts 20 · Long 1', report)
        self.assertIn('На проверке 1 · остановлено 1 · неопределённо 1 · не подтверждено 3', report)
        self.assertIn('Прошедшее расписание, сверить в Studio: 1', report)
        self.assertIn('Последнее подтверждение приватности:', report)

    def test_conflict_and_owner_authorization(self):
        state = {'completed': [kept('conflict001'), scheduled('conflict001', 1)]}
        self.assertEqual(self.send('/buffer 7', state, owner=41), '')
        self.assertIn('конфликт 1', self.send('/buffer 7', state))
        self.assertIn('Приватный запас: Shorts 0', self.send('/buffer 7', state))
        self.assertIn('Используйте /buffer 7 или /buffer 14', self.send('/buffer 28', state))
