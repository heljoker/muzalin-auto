"""Reproduce the external editor contract with no model, Telegram or GPU calls."""
from concurrent.futures import Future
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

from test_core import pipeline, poll
from test_smart_production import draft, record
from test_art_bridge import MemoryGitHub, CFG
import art_bridge as art
import codex_smart as smart


class EditorResilience(TestCase):
    def setUp(self):
        self.cfg = dict(CFG, codex_smart=True, studio_event_branch='fixture',
                        short=dict(words_min=155, words_max=195))
        self.job = dict(id='fixture', kind='short', script_revision=1,
                        topic=dict(title='Device'), draft=draft())
        self.req = smart.request(self.job)
        self.key = art.digest(self.req)
        self.answer = record(self.req['route'], 'ChatGPT', request_digest=self.key,
                             fact_checked=True, draft=draft(),
                             evidence=[dict(claim='A documented example', url='https://example.org/doc')])

    def test_preflight_returns_all_structural_errors_and_preserves_input(self):
        bad = deepcopy(self.answer)
        bad['request_digest'] = 'wrong'
        bad['draft']['scenes'][0]['narration'] = '512GB'
        bad['draft']['scenes'][1]['role'] = 'context'
        before = deepcopy(bad)
        with self.assertRaises(ValueError) as err:
            smart.validate(self.req, bad, self.cfg)
        for marker in ('request_digest:', 'scenes.role:', 'scenes[0].narration:', 'mid_hook:'):
            self.assertIn(marker, str(err.exception))
        self.assertEqual(bad, before)
        good = deepcopy(self.answer)
        smart.validate(self.req, good, self.cfg)
        self.assertEqual(good, self.answer)

    def test_compact_source_unit_keeps_original_quote(self):
        quote = 'A 512GB model is available for testing.'
        item = dict(claim='512 GB of storage.', url='https://example.org/doc', excerpt=quote)
        self.assertEqual(smart._opening_source('512 GB of storage.', [item], {}, None)['excerpt'], quote)
        with self.assertRaisesRegex(ValueError, 'HOOK_EVIDENCE'):
            smart._opening_source('512 TB of storage.', [item], {})
        with self.assertRaisesRegex(ValueError, 'HOOK_EVIDENCE'):
            smart._opening_source('512 GB of storage.', [dict(item, excerpt='A 512GBps network device.')], {})

    def test_two_repairs_then_manual_and_timeout(self):
        memory = MemoryGitHub()
        bridge = art.Bridge(self.cfg, session=memory, token='fixture')
        root = '/contents/editor/' + self.key + '/'
        def publish(data):
            memory.files[root+'review.json', None] = art.canonical(data)
        with patch.object(bridge, 'notify') as notify:
            self.assertIsNone(smart.exchange(bridge, self.req, self.cfg))
            self.assertIn('manual_script', smart.exchange(bridge, self.req, self.cfg, expired=True))
            for n in range(3):
                bad = deepcopy(self.answer)
                bad['draft']['scenes'][1]['role'] = 'wrong'+str(n)
                publish(bad)
                if n < 2:
                    with self.assertRaises(ValueError):
                        smart.exchange(bridge, self.req, self.cfg)
                else:
                    result = smart.exchange(bridge, self.req, self.cfg)
                    self.assertIn('wrong2', result['manual_script'])
                    self.assertNotIn('editor_receipt', result)
            self.assertIn((root+'repair-1.json',None), memory.files)
            self.assertIn((root+'repair-2.json',None), memory.files)
            self.assertNotIn((root+'repair-3.json',None), memory.files)
            self.assertEqual(notify.call_count,3)
            publish(self.answer)
            self.assertTrue(smart.reviewed(dict(self.job,**smart.exchange(bridge,self.req,self.cfg,expired=True))))

    def test_manual_transition_rolls_back_then_resends_and_does_not_dispatch(self):
        poll._queue_editor(self.job)
        state = dict(current=self.job, queue=[dict(id='next')])
        f = Future()
        f.set_result(smart.manual_result(self.req,self.answer,'bad response'))
        task = self.key,f,0
        with patch.object(poll,'save_state'), patch.object(poll.common,'persist',side_effect=[False,True]), \
             patch.object(poll,'_send_script') as send, patch.object(poll,'_start_worker') as start:
            poll._tick_editor(self.cfg,state,task,Mock())
            self.assertEqual(self.job['status'],'await_editor')
            self.assertFalse(state.get('art_cancellations'))
            send.assert_not_called()
            poll._tick_editor(self.cfg,state,task,Mock())
            self.assertEqual(self.job['status'],'await_script_approval')
            self.assertEqual(self.job['script_revision'],2)
            self.assertIn('manual_script',self.job)
            self.assertNotIn('draft',self.job)
            self.assertNotIn('editor_receipt',self.job)
            self.assertEqual(len(state['art_cancellations']),1)
            self.assertEqual(state['queue'],[dict(id='next')])
            send.assert_called_once()
            start.assert_not_called()
            self.assertIsNone(poll._tick_editor(self.cfg,state,task,Mock()))

    def test_existing_reject_recovers_lost_signal_without_new_repair(self):
        memory = MemoryGitHub()
        bridge = art.Bridge(self.cfg, session=memory, token='fixture')
        root = '/contents/editor/' + self.key + '/'
        bad = deepcopy(self.answer)
        bad['draft']['scenes'][1]['role'] = 'context'
        memory.files[root+'review.json',None] = art.canonical(bad)
        with patch.object(bridge,'notify',side_effect=[art.BridgeError('SIGNAL_CONFLICT'),True]) as send:
            with self.assertRaisesRegex(art.BridgeError,'SIGNAL_CONFLICT'):
                smart.exchange(bridge,self.req,self.cfg)
            old = memory.files[root+'repair-1.json',None]
            with self.assertRaisesRegex(smart.EditorRejected,'scenes.role'):
                smart.exchange(bridge,self.req,self.cfg)
            self.assertEqual(memory.files[root+'repair-1.json',None],old)
            self.assertNotIn((root+'repair-2.json',None),memory.files)
            self.assertEqual(send.call_count,2)

    def test_news_preflight_uses_verbatim_compact_source_without_mutating_answer(self):
        import json
        req = deepcopy(self.req)
        req['topic'] = dict(kind='news', title='Storage test', source_url='https://example.org/doc')
        answer = deepcopy(self.answer)
        answer['request_digest'] = art.digest(req)
        answer['draft']['scenes'][0]['narration'] = '512 GB of storage '+ ' example'*24
        quote = 'A 512GB model is available for testing.'
        answer['evidence'] = [dict(claim='512 GB of storage.', url=req['topic']['source_url'], excerpt=quote)]
        before = deepcopy(answer)
        context = ('SOURCE\n'+json.dumps(dict(article_text=quote)), '')
        with patch.object(pipeline,'news_context',return_value=context), \
             patch('llm.ask_json') as ask:
            result = smart.validate(req,answer,dict(self.cfg,editor_quantity_evidence=True))
            self.assertEqual(result['opening_evidence']['excerpt'],quote)
            self.assertEqual(before,answer)
            ask.assert_not_called()
