"""Simulate the missed post-sample event and the explicit Telegram recovery route."""
import json
from concurrent.futures import Future
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock, patch

from test_core import poll, common
import art_bridge as art
import studio_sample


class Recovery(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        for obj, attr in [(poll,'save_state'), (poll,'tg'), (common,'persist'),
                          (poll,'_start_worker'), (poll,'_clear_inline_buttons')]:
            stack.enter_context(patch.object(obj,attr))
        stack.enter_context(patch.object(poll,'_authorized',return_value=True))
        self.cfg = common.load_config()
        self.job = j = dict(id='pixel',kind='short',draft={'title':'Phone'},script_revision=1,
                            status='await_art',voice_artifact_run_id=17)
        j['editor_receipt'] = dict(revision=1,draft=art.digest(j['draft']))
        self.ref = j['art_request'] = dict(job_id=j['id'],draft_id=art.draft_id(j),voice_run_id=17,
                                          key='a'*64,digest='b'*64,motion_version=6)
        self.state = dict(current=j)
        self.button = poll._recovery_buttons(j)[0][0]['callback_data']
        self.identity = ('pixel', self.ref['draft_id'], 17, self.ref['key'], 0)

    def click(self, data, cid='cb'):
        poll.on_callback(dict(id=cid,data=data),self.cfg,self.state)

    def test_existing_voice_restarts_once_and_never_approves_upload(self):
        self.click(self.button)
        self.click(self.button)
        self.click(self.button,'new')
        restored = json.loads(json.dumps(self.state))
        self.assertEqual(len(restored['art_cancellations']),1)
        job = restored['current']
        self.assertTrue(job['visual_recovery'])
        self.assertEqual(job['voice_artifact_run_id'],17)
        self.assertNotIn('approve_mix',job)
        self.assertNotIn('art_request',job)
        poll._resume_current(restored)
        poll._start_worker.assert_called_once_with(restored,job,'render')

    def test_stale_or_unapproved_or_running_cannot_switch(self):
        for i, change in enumerate([{'kind':'long'}, {'script_revision':2}, {'video_id':'v'},
                                     {'voice_artifact_run_id':18}, {'editor_receipt':None},
                                     {'status':'await_mix'}, {'art_receipt':{'x':1}}]):
            with self.subTest(change=change), patch.dict(self.job,change):
                self.click(self.button,str(i))
                self.assertNotIn('visual_recovery',self.job)
        self.click(self.button[:-1]+'0')
        with patch.dict(self.state,worker={'run_id':1}):
            self.click(self.button,'other')
        self.assertNotIn('visual_recovery',self.job)
        poll._start_worker.assert_not_called()

    def test_stop_and_failed_persistence(self):
        with patch.dict(self.state,control={'stopped':True}):
            self.click(self.button)
        self.assertNotIn('visual_recovery',self.job)
        common.persist.return_value=False
        with self.assertRaises(RuntimeError):
            poll._recover_visuals(self.cfg,self.state,self.job,self.button.split(':')[2:])
        self.assertEqual(self.job['status'],'await_art')
        self.assertFalse(self.state['art_cancellations'])

    def test_explicit_approval_with_fallback(self):
        self.job.update(status='await_script_approval')
        self.job.pop('art_request')
        self.job.pop('voice_artifact_run_id')
        self.click('approve_basic:pixel:0')
        poll._start_worker.assert_not_called()
        self.click('approve_basic:pixel:1','new')
        self.assertTrue(self.job['visual_recovery'])
        poll._start_worker.assert_called_once_with(self.state,self.job,'voice')

    def after_deadline(self, receipt):
        self.job['art_wait'] = dict(key=self.ref['key'], started=1, last_observed=2,
                                    escalated=True,revision_checked=True,reconciled=True,reconcile_due=True)
        request=Future()
        request.set_result((self.ref,receipt))
        poll._tick_art(self.cfg,self.state,(self.identity,request,0),Mock())

    def test_timeout_pauses_and_restart_reopens(self):
        self.after_deadline(None)
        self.assertTrue(self.job['art_retry_paused'])
        self.assertEqual(self.job['bridge_code'],'ART_WAIT_TIMEOUT')
        poll._restart(self.state,self.cfg)
        self.assertNotIn('art_wait',self.job)
        self.assertNotIn('art_retry_paused',self.job)
        self.assertEqual(self.job['voice_artifact_run_id'],17)

    def test_receipt_beats_deadline(self):
        self.after_deadline({'approved':True})
        self.assertEqual(self.job['status'],'queued_render')
        self.assertNotIn('visual_recovery',self.job)

    def test_replay_exact_sample_only(self):
        bridge=object.__new__(art.Bridge)
        bridge.notify=Mock(return_value=True)
        bridge.cancelled=Mock(return_value=False)
        revision='d'*40
        sample={'request_digest':self.ref['digest'],'commit':revision}
        bridge._json=Mock(side_effect=[sample,None,{'type':'file','size':950},None])
        self.assertTrue(bridge.replay_layers(self.ref))
        bridge.notify.assert_called_once_with('layers',self.ref['key'],revision,retry_from={None,revision},replay=True)
        for replies in [[sample,None,None,None], [sample,None,{'type':'file','size':2},{'approved':True}]]:
            bridge._json=Mock(side_effect=replies)
            self.assertFalse(bridge.replay_layers(self.ref))
        bridge._json=Mock(side_effect=[sample,{'error':'KeyError'}])
        with self.assertRaisesRegex(art.BridgeError,'SAMPLE_RENDER_FAILED'):
            bridge.replay_layers(self.ref)
        self.assertEqual(bridge.notify.call_count,1)

    def test_diagnostics_do_not_forward_provider_text(self):
        error=ValueError('SAMPLE_CLIP_SCHEMA_INVALID: shot 12; private detail')
        self.assertEqual(studio_sample.diagnostic(error),
                         dict(error='ValueError',code='SAMPLE_CLIP_SCHEMA_INVALID',shot=12))
        self.assertEqual(studio_sample.diagnostic(KeyError('file'))['field'],'file')
        self.assertEqual(studio_sample.diagnostic(KeyError('secret')),{'error':'KeyError'})

    def test_exact_delivery_migrates_once_without_overwriting_other_work(self):
        import base64
        bridge=object.__new__(art.Bridge)
        bridge.event_branch='test'
        key,revision=self.ref['key'],'e'*40
        previous=dict(stage='layers',key=key,version=1,revision=None)
        def read(*args,**kwargs):
            return dict(sha='test',content=base64.b64encode(art.canonical(previous)))
        def write(*args,payload,**kwargs):
            previous.update(json.loads(base64.b64decode(payload['content'])))
            return True
        bridge._call,bridge._json=write,read
        def replay():
            return bridge.notify('layers',key,revision,retry_from={None,revision},replay=True)
        self.assertTrue(replay())
        self.assertEqual(previous['revision'],revision)
        self.assertTrue(replay())
        self.assertFalse(replay())
        previous.update(key='b'*64,revision=None)
        self.assertFalse(replay())
        previous.update(key=key,revision='f'*40)
        self.assertFalse(replay())

    def test_interrupted_sample_claim_dispatches_only_once(self):
        from test_art_bridge import MemoryGitHub, CFG
        memory=MemoryGitHub()
        bridge=art.Bridge(CFG,session=memory,token='fixture')
        key=self.ref['key']
        revision='d'*40
        sample={'request_digest':self.ref['digest'],'commit':revision}
        root=bridge._path(key,'samples/'+revision+'/')
        memory.files[bridge._path(key,'sample.json'),None]=art.canonical(sample)
        memory.files[root+'started.json',None]=art.canonical(sample)
        with patch.object(studio_sample.common,'gh') as dispatch:
            self.assertTrue(bridge.replay_layers(self.ref))
            self.assertFalse(bridge.replay_layers(self.ref))
            memory.files.pop((root+'redispatched.json',None))
            memory.files[root+'executing.json',None]=art.canonical(sample)
            self.assertFalse(bridge.replay_layers(self.ref))
            dispatch.assert_called_once()

    def test_paused_check_keeps_pending_future(self):
        self.job['art_retry_paused']=True
        task=self.identity,Future(),0
        pool=Mock()
        self.assertIs(poll._tick_art(self.cfg,self.state,task,pool),task)
        pool.submit.assert_not_called()

    def late_probe(self, result, cancelled=False, invalid=False):
        self.after_deadline(None)
        self.job['art_wait']['last_observed'] = poll.time.time() - 950
        pool = Mock()
        future = Future()
        pool.submit.return_value = future
        with patch.object(art, 'Bridge') as factory:
            bridge = factory.return_value
            bridge._json.return_value = result
            bridge.cancelled.return_value = cancelled
            bridge._accept_receipt.return_value = result
            if invalid:
                bridge._accept_receipt.side_effect = art.BridgeError('Результат не подтверждён')
            task = poll._tick_art(self.cfg, self.state, None, pool)
            try:
                future.set_result(pool.submit.call_args.args[0]())
            except Exception as error:
                future.set_exception(error)
            next_task = poll._tick_art(self.cfg, self.state, task, pool)
            bridge.notify.assert_not_called()
            bridge.pending_short.assert_not_called()
            bridge.repair.assert_not_called()
            return bridge, next_task

    def test_late_validated_package(self):
        bridge, _ = self.late_probe({'commit':'f'*40})
        bridge._accept_receipt.assert_called_once()
        self.assertEqual(self.job['status'], 'queued_render')
        self.assertNotIn('art_retry_paused', self.job)
        self.assertNotIn('bridge_code', self.job)

    def test_late_missing_or_cancelled(self):
        for result, cancelled in [(None,False), ({'approved':True}, True)]:
            bridge, task = self.late_probe(result, cancelled)
            bridge._accept_receipt.assert_not_called()
            self.assertGreater(task[2], poll.time.monotonic() + 175)
            self.assertEqual(self.job['status'], 'await_art')
            self.assertTrue(self.job['art_retry_paused'])

    def test_late_invalid_and_expiry(self):
        self.after_deadline(None)
        self.assertFalse(poll._late_layers(self.job))
        _, task = self.late_probe({'approved':False}, invalid=True)
        self.assertIsNone(task)
        self.assertEqual(self.job['bridge_code'], 'RECEIPT_SCHEMA_INVALID')
        self.assertFalse(poll._late_layers(self.job))
        self.assertEqual(self.job['status'], 'await_art')

    def test_stop_and_other_pauses_prevent_late_check(self):
        self.after_deadline(None)
        self.job['art_wait']['last_observed'] = poll.time.time() - 950
        pool = Mock()
        self.state['control'] = {'stopped': True}
        poll._tick_art(self.cfg, self.state, None, pool)
        self.state['control'] = {}
        self.job['bridge_code'] = 'SAMPLE_RENDER_FAILED'
        poll._tick_art(self.cfg, self.state, None, pool)
        pool.submit.assert_not_called()

    def test_missing_late_validator_warns_once_and_never_approves(self):
        self.after_deadline(None)
        self.job['art_wait']['last_observed'] = poll.time.time() - 950
        poll.tg.send.reset_mock()
        for _ in range(2):
            future = Future()
            future.set_exception(art.BridgeError('BRIDGE_VALIDATOR_UNAVAILABLE'))
            task = poll._tick_art(self.cfg, self.state, (self.identity, future, 0), Mock())
            self.assertGreater(task[2], poll.time.monotonic() + 175)
        poll.tg.send.assert_called_once()
        self.assertIn('FFmpeg', poll.tg.send.call_args.args[0])
        self.assertEqual(self.job['status'], 'await_art')
        self.assertNotIn('art_receipt', self.job)
