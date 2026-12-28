"""Deterministic acceptance of topic opportunities through the sole coordinator."""
import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[1] / 'src'
UTC = dt.timezone.utc
MONDAY = dt.datetime(2026, 12, 21, tzinfo=UTC)
CFG = {'schedule': {
    'short_slots_utc': ['03:00', '09:00', '15:00'],
    'long_slots_utc': [{'weekday': 1, 'time_utc': '18:00'},
                       {'weekday': 4, 'time_utc': '18:00'}],
    'catchup_hours': 2,
}}


def load(name):
    spec = importlib.util.spec_from_file_location(name, SOURCE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[name] = module
    return module


class ScheduleSlots(unittest.TestCase):
    def setUp(self):
        self.deps = {name: Mock() for name in (
            'common llm news prompts tg trends long_form pipeline topic_task requests yt'
        ).split()}
        self.common = self.deps['common']
        self.common.NL = '\n'
        self.common.env.return_value = '42'
        self.common.STATE_FILE.exists.return_value = False
        self.common.load_config.return_value = CFG
        self.deps['tg'].get_updates.return_value = []
        with patch.dict(sys.modules, self.deps):
            self.scheduler = load('send_topics')
            load('shot_beats')
            self.poll = load('poll')
        self.addCleanup(self.poll._dispatch_pool.shutdown)
        self.poll.save_state = Mock()

    def test_week_through_poll_main_and_persisted_restart(self):
        after_save = {}
        def persist(_):
            # Mock the existing persistent boundary, not the schedule or queue.
            value = self.poll.save_state.call_args.args[0]
            after_save.clear()
            after_save.update(json.loads(json.dumps(value)))
            return True
        self.common.persist.side_effect = persist
        self.poll.load_state.side_effect = lambda: json.loads(json.dumps(after_save))

        class FixedClock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return clock if tz is None else clock.astimezone(tz)

        requests = []
        with patch.dict(os.environ, POLL_MINUTES='0'), patch.object(dt, 'datetime', FixedClock):
            for day in range(7):
                for hour in (3, 9, 15, 18):
                    clock = MONDAY + dt.timedelta(days=day, hours=hour)
                    self.poll.main()
                    item = after_save.get('topic_request')
                    expected = hour != 18 or day in (1, 4)
                    self.assertEqual(item is not None, expected)
                    if expected:
                        requests.append((day, hour, item['kind'], item['slot']))
                        self.poll.main()
                        self.assertEqual(after_save['topic_request'], item)
                        # Simulate completion and dismissal of the proposal.
                        after_save.pop('topic_request')
                        self.poll.main()
                        self.assertNotIn('topic_request', after_save)
        self.assertEqual(requests, [
            (day, hour, 'long' if hour == 18 else 'short',
             f"{'long' if hour == 18 else 'short'}@{hour:02}:00")
            for day in range(7) for hour in (3, 9, 15, 18) if hour != 18 or day in (1, 4)
        ])
        self.assertEqual(len(requests), 23)
        self.common.dispatch_worker.assert_not_called()
        self.deps['yt'].publish.assert_not_called()

    def test_busy_overlap_expiry_and_visibility(self):
        start = MONDAY + dt.timedelta(days=1, hours=9)
        cfg = {'schedule': {'short_slots_utc': ['09:00', '09:00', '25:20'],
                            'long_slots_utc': [{'weekday': 1, 'time_utc': '09:00'}],
                            'catchup_hours': 1}}
        for field in ('current', 'queue', 'worker', 'proposal', 'topic_request'):
            busy = {field: [True]}
            self.poll._schedule_topics(cfg, busy, start)
            self.assertEqual(busy, {field: [True]})
        for flag in ('stopped', 'dispatch_uncertain'):
            busy = {'control': {flag: True}}
            self.poll._schedule_topics(cfg, busy, start)
            self.assertNotIn('topic_request', busy)
        state = {}
        # Late catch-up while still inside the window, then 30 minutes between requests.
        self.poll._schedule_topics(cfg, state, start + dt.timedelta(minutes=15))
        self.assertEqual(state.pop('topic_request')['slot'], 'short@09:00')
        self.poll._schedule_topics(cfg, state, start + dt.timedelta(minutes=44))
        self.assertNotIn('topic_request', state)
        self.poll._schedule_topics(cfg, state, start + dt.timedelta(minutes=45))
        self.assertEqual(state.pop('topic_request')['slot'], 'long@09:00')
        late = start + dt.timedelta(minutes=61)
        self.poll._schedule_topics(cfg, {}, late)
        self.assertIn('пропущено: 09:00 Short, 09:00 Long', self.scheduler.schedule_status(cfg, {}, late))
        self.assertIn('запрошено: 09:00 Short, 09:00 Long', self.scheduler.schedule_status(cfg, state, late))

    def test_legacy_config_and_receipts(self):
        now = MONDAY + dt.timedelta(days=1, hours=3)
        state = {}
        legacy = {'schedule': {'long_weekdays': [1]}}
        self.poll._schedule_topics(legacy, state, now)
        self.assertEqual(state.pop('topic_request')['slot'], 'short@03:00')
        self.poll._schedule_topics(legacy, state, now)
        self.assertEqual(state.pop('topic_request')['slot'], 'long@03:00')
        self.assertEqual(state['scheduled_offers']['formats'], ['long', 'short'])

        previous = {'scheduled_offers': {'date': now.date().isoformat(), 'formats': ['short']}}
        self.assertIsNone(self.scheduler.scheduled_slot(CFG, previous, now))
        self.poll._schedule_topics(CFG, previous, now + dt.timedelta(hours=6))
        self.assertEqual(previous['scheduled_offers']['slots'], ['short@03:00', 'short@09:00'])
        self.assertIsNone(self.scheduler.scheduled_slot(CFG, {'sched_done': now.date().isoformat()}, now))
        disabled = {'schedule': {'short_slots_utc': ['03:00'], 'catchup_hours': -1}}
        self.assertIsNone(self.scheduler.scheduled_slot(disabled, {}, now))
