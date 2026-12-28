"""Offline Telegram confirmation and YouTube status contract tests."""
import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / 'src'
VIDEO = '123456789ab'
OTHER = 'abcdefghijk'


def load(name):
    spec = importlib.util.spec_from_file_location(name, SRC / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[name] = module
    return module


class YouTubeSchedule(unittest.TestCase):
    def setUp(self):
        deps = {name: Mock() for name in ('common llm long_form pipeline send_topics topic_task tg requests yt').split()}
        self.common, self.tg, self.yt = (deps[n] for n in ('common', 'tg', 'yt'))
        self.common.NL = '\n'
        self.common.env.return_value = '42'
        self.common.persist.return_value = True
        self.session = Mock()
        self.auth = Mock(return_value=self.session)
        self.session.__enter__ = Mock(return_value=self.session)
        self.session.__exit__ = Mock(return_value=False)
        self.session.put.return_value.status_code = 200
        with patch.dict(sys.modules, deps):
            self.api = load('youtube_schedule')
            load('shot_beats')
            self.poll = load('poll')
        self.api._session = self.auth
        self.addCleanup(self.poll._dispatch_pool.shutdown)
        env = patch.dict(os.environ, TELEGRAM_OWNER_ID='', MUZALIN_PRIVATE_ONLY='0')
        env.start()
        self.addCleanup(env.stop)
        self.utc = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8)).isoformat(timespec='seconds')
        self.when = self.api.normalize_time(self.utc)
        self.job = dict(id='job', status='await_ready', kind='short', video_id=VIDEO,
                        topic={'title': 'Fixture'}, voice_only_for=VIDEO, claims_for=VIDEO)
        self.state = {'queue': [], 'current': self.job}
        self.update = 0

    def send(self, text, *, callback=False):
        self.update += 1
        sender = {'id': 42}
        msg = dict(chat=sender, message_id=self.update, text=text, **{'from': sender})
        value = ({'callback_query': dict(id=str(self.update), message=msg, data=text, **{'from': sender})}
                 if callback else {'message': msg})
        self.poll.consume_update(dict(value, update_id=self.update), {}, self.state)

    def draft(self):
        self.send('/schedule ' + self.utc)
        return self.job['schedule_intent']['nonce']

    def action(self, verb, nonce, video=VIDEO):
        self.send(f'{verb}:job:{video}:{nonce}', callback=True)

    def response(self, *, video=VIDEO, **status):
        r = Mock(status_code=200)
        r.json.return_value = {'items': [{'id': video, 'status': {'privacyStatus': 'private', 'license': 'youtube', 'embeddable': True, 'publicStatsViewable': True, **status}}]}
        return r

    def test_invalid_times_claims_and_private_only(self):
        for value in ('2020-01-01T00:00Z', '2027-01-01 12:00', '2027-01-01T12:00',
                      '2027-02-30T18:00Z', '2027-01-01T10:00-00:00'):
            self.send('/schedule ' + value)
            self.assertNotIn('schedule_intent', self.job)
        self.job.update(kind='unknown')
        self.send('/schedule ' + self.utc)
        self.assertNotIn('schedule_intent', self.job)
        self.job.update(kind='short', claims_for=OTHER)
        self.send('/schedule ' + self.utc)
        self.assertNotIn('schedule_intent', self.job)
        self.job.update(claims_for=VIDEO, mix_run=99, approve_mix='stale', mix_hash='new')
        self.send('/schedule ' + self.utc)
        self.assertNotIn('schedule_intent', self.job)
        self.job.pop('mix_run')
        nonce = self.draft()
        with patch.dict(os.environ, MUZALIN_PRIVATE_ONLY='1'):
            self.action('sconfirm', nonce)
            self.send('/schedule_status')
            with self.assertRaises(RuntimeError):
                self.api.schedule(VIDEO, self.when)
        self.yt._credentials.assert_not_called()
        self.auth.assert_not_called()

    def test_cancel_stale_confirmation_and_normalized_exact_update(self):
        old = self.draft()
        self.action('scancel', old)
        self.assertNotIn('schedule_intent', self.job)
        nonce = self.draft()
        self.action('sconfirm', old)
        self.action('sconfirm', nonce, OTHER)
        self.session.put.assert_not_called()
        self.session.get.side_effect = [self.response(embeddable=False, publicStatsViewable=True,
                                                     selfDeclaredMadeForKids=True, license='creativeCommon'),
                                        self.response(publishAt=self.when)]
        remote = {'selfDeclaredMadeForKids': True, 'containsSyntheticMedia': False}
        def ensure_saved(*args, **kwargs):
            remote.update(kwargs['json']['status'])
            durable = self.common.persist.call_args.args[0]
            assert durable == 'schedule: authorized'
            assert self.job['schedule_intent']['phase'] == 'sending'
            return Mock(status_code=200)
        self.session.put.side_effect = ensure_saved
        self.action('sconfirm', nonce)
        self.action('sconfirm', nonce)
        self.assertIsNone(self.state['current'])
        self.assertEqual(self.state['completed'][0]['publication_decision'], 'scheduled')
        self.session.put.assert_called_once()
        body = self.session.put.call_args.kwargs['json']
        self.assertEqual(body, {'id': VIDEO, 'status': {
            'privacyStatus': 'private', 'publishAt': self.when, 'embeddable': False,
            'publicStatsViewable': True, 'license': 'creativeCommon',
        }})
        self.assertIs(remote['selfDeclaredMadeForKids'], True)
        self.assertIs(remote['containsSyntheticMedia'], False)
        self.yt.publish.assert_not_called()

    def test_missing_or_invalid_current_settings_block_put(self):
        nonce = self.draft()
        for key, invalid in [('license', 'other'), ('embeddable', 0), ('publicStatsViewable', 'false')]:
            for absent in (True, False):
                r = self.response()
                fields = r.json.return_value['items'][0]['status']
                if absent:
                    fields.pop(key)
                else:
                    fields[key] = invalid
                self.session.get.return_value = r
                self.action('sconfirm', nonce)
                self.assertIn(key, self.tg.send.call_args.args[0])
                self.assertEqual(self.job['schedule_intent']['phase'], 'draft')
        self.session.put.assert_not_called()

    def test_timeout_then_persisted_reconciliation_never_resends(self):
        nonce = self.draft()
        self.session.put.side_effect = TimeoutError('lost response')
        self.session.get.side_effect = [
            self.response(), self.response(video=OTHER, publishAt=self.when),
            self.response(publishAt=self.when),
        ]
        self.action('sconfirm', nonce)
        self.assertEqual(self.job['schedule_intent']['phase'], 'sending')
        self.state = json.loads(json.dumps(self.state))
        self.job = self.state['current']
        self.action('scancel', nonce)
        self.action('publish', VIDEO)
        self.send('keep_private:job', callback=True)
        self.yt.publish.assert_not_called()
        self.yt.ensure_private.assert_not_called()
        self.send('/schedule_status')
        self.assertEqual(self.state['completed'][0]['schedule_intent']['phase'], 'scheduled')
        self.session.put.assert_called_once()
        self.assertTrue(all(call.kwargs['params']['id'] == VIDEO for call in self.session.get.call_args_list))

    def test_schedule_rejects_non_private_and_conflicting_existing_time(self):
        public = self.response()
        public.json.return_value['items'][0]['status']['privacyStatus'] = 'public'
        self.session.get.side_effect = [public, self.response(publishAt=(dt.datetime.fromisoformat(self.when) + dt.timedelta(days=1)).isoformat())]
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, 'без другого расписания'):
                self.api.schedule(VIDEO, self.when)
        self.session.put.assert_not_called()

    def test_ordinary_publish_and_keep_private(self):
        self.yt.publish.return_value = 'public'
        self.send('publish:job:' + VIDEO, callback=True)
        self.yt.publish.assert_called_once_with(VIDEO)
        self.assertEqual(self.state['completed'][0]['publication_decision'], 'published')
        self.state['current'] = dict(self.job, id='second', status='await_ready')
        self.yt.ensure_private.return_value = 'private'
        self.send('keep_private:second', callback=True)
        self.yt.ensure_private.assert_called_once_with(VIDEO)
        self.assertEqual(self.state['completed'][-1]['publication_decision'], 'kept_private')
        self.auth.assert_not_called()
