import json
import unittest
from unittest.mock import Mock, patch

from test_core import pipeline
from test_poll_controls import Controls


class DraftRetry(unittest.TestCase):
    def test_real_short_creation_reuses_source_and_returns_last_draft(self):
        topic = {'kind':'news','title':'Test','angle':'Device','source_url':'https://example.test'}
        scene = lambda role, text: dict(role=role, narration=text, visual_query='device')
        def draft(number):
            return dict(title='Test', description='Description', keywords=list('abcde'),
                        tags=[f'tag{i}' for i in range(8)], scenes=[
                scene('opening_hook', f'{number} devices ' + 'word ' * 22),
                *[scene('body','word ' * 12) for _ in range(5)],
                scene('mid_hook','But why?'),
                scene('body','word ' * 61),
                scene('audience_question','What would you choose? Tell us in the comments.'),
                scene('final_cta','Like, subscribe and share with friends.'),
            ])
        cfg = {'short': {'words_min':155,'words_max':195,'min_seconds':62,'max_seconds':90},
               'channel_name':'Test','niche':'tech'}
        provider = dict(name='openrouter', models=[next(iter(pipeline.llm.OPENROUTER_MODELS))],
                        key='fixture', base=pipeline.llm.OPENROUTER_BASE)
        for sequence in ((88,3),(88,89,90)):
            responses = []
            for number in sequence:
                r = Mock(status_code=200)
                r.json.return_value = {'choices':[{'message':{'content':json.dumps(draft(number))}}]}
                responses.append(r)
            with self.subTest(sequence=sequence), patch.object(pipeline, 'news_context',
                 return_value=('SOURCE\n{"article_text":"3 devices are tested."}', 'Use only source.')) as source, \
                 patch.object(pipeline.editorial, 'review', return_value=[]), \
                 patch.object(pipeline.llm, 'active_providers', return_value=[provider]), \
                 patch.object(pipeline.llm, '_blocked', {}), patch.object(pipeline.llm, '_dead', set()), \
                 patch.object(pipeline.llm, '_unavailable_models', set()), \
                 patch.object(pipeline.llm, '_spend'), patch.object(pipeline.llm, '_record_token_usage'), \
                 patch.object(pipeline.llm._session,'post',side_effect=responses) as post:
                result = pipeline.create_draft({'id':'job', 'topic':topic},cfg)
            source.assert_called_once()
            self.assertEqual(post.call_count,len(sequence))
            self.assertIn('Число первого хука',post.call_args_list[1].kwargs['json']['messages'][0]['content'])
            if sequence[-1] == 3:
                self.assertIn('draft', result)
                self.assertNotIn('manual_script', result)
            else:
                self.assertNotIn('draft', result)
                self.assertEqual(json.loads(result['manual_script']), draft(90))

    def test_no_available_provider_returns_empty_template_not_draft(self):
        attempt = Mock(side_effect=RuntimeError('provider unavailable'))
        result = pipeline.retry_draft({'id':'j'}, {}, attempt)
        self.assertIn('ПУСТОЙ ШАБЛОН', result['manual_script'])
        self.assertNotIn('draft', result)
        attempt.assert_called_once()

    def test_empty_nemotron_switches_to_direct_and_bounds_attempts(self):
        llm = pipeline.llm
        models = list(llm.OPENROUTER_MODELS)
        provider = dict(name='openrouter', models=models, key='fixture', base=llm.OPENROUTER_BASE)
        empty = Mock(status_code=200)
        empty.json.return_value = {
            'choices':[{'message':{'content':''},'finish_reason':'length'}],
            'usage':{'completion_tokens':12000,'completion_tokens_details':{'reasoning_tokens':12000}},
        }
        good = Mock(status_code=200)
        good.json.return_value = {'choices':[{'message':{'content':'{"ok":true}'}}]}
        invalid = Mock(status_code=200)
        invalid.json.return_value = {'choices':[{'message':{'content':'{"last":"nonempty"}'}}]}
        scenarios = (
            ('valid', [empty, empty, good]),
            ('empty', [empty, empty, empty]),
            ('retain', [invalid, empty, empty]),
            ('edit', [empty, empty, good]),
        )
        for mode, responses in scenarios:
            with self.subTest(mode=mode), patch.object(llm,'active_providers',return_value=[provider]), \
                 patch.object(llm,'_blocked',{}), patch.object(llm,'_dead',set()), \
                 patch.object(llm,'_unavailable_models',set()), patch.object(llm,'_spend'), \
                 patch.object(llm,'_record_token_usage') as usage, \
                 patch.object(llm._session,'post',side_effect=responses) as post:
                def attempt(job, cfg):
                    job['draft'] = llm.ask_json('script',cfg,check=lambda obj:obj.get('ok') is True)
                    return job
                if mode == 'edit':
                    self.assertEqual(llm.ask_edited_json('edit',{},check=lambda obj:obj.get('ok')),
                                     {'ok':True})
                else:
                    result = pipeline.retry_draft({'id':'j','topic':{'title':'Saved'}}, {}, attempt)
                    self.assertEqual(result['topic']['title'], 'Saved')
                    if mode == 'empty':
                        self.assertIn('ПУСТОЙ ШАБЛОН',result['manual_script'])
                        self.assertNotIn('draft',result)
                    elif mode == 'retain':
                        self.assertEqual(result['manual_script'],'{"last":"nonempty"}')
                        self.assertNotIn('draft',result)
                    else:
                        self.assertEqual(result['draft'],{'ok':True})
                self.assertEqual(post.call_count,3)
                self.assertEqual(usage.call_count,3)
                bodies = [call.kwargs['json'] for call in post.call_args_list]
                for body, call in zip(bodies, post.call_args_list):
                    self.assertEqual(body['max_tokens'],12000)
                    self.assertFalse(call.kwargs['allow_redirects'])
                    self.assertEqual(body['provider']['max_price'],dict(prompt=0,completion=0,request=0))
                self.assertNotIn('reasoning',bodies[0])
                for body in bodies[2 if mode == 'retain' else 1:]:
                    self.assertEqual(body['reasoning'], {'effort':'none'})
                    self.assertEqual(body['chat_template_kwargs'], {'enable_thinking':False})
                if mode != 'retain':
                    self.assertEqual([b['model'] for b in bodies],[models[0],models[0],models[1]])


class ManualDraft(unittest.TestCase):
    setUp = Controls.setUp
    event = Controls.event

    def test_approval_is_blocked_until_valid_edit_and_new_button(self):
        self.job['manual_script'] = '[ПУСТОЙ ШАБЛОН]'
        self.event('approve_script:j:2', button=True)
        self.p._start_worker.assert_not_called()
        self.event('edit_script:j:2', button=True, cid='edit')
        with patch.object(self.p.pipeline,'apply_edited_draft',side_effect=ValueError('invalid')):
            self.p._accept_edit('still invalid', {}, self.state, self.job)
        self.assertEqual(self.job['manual_script'], '[ПУСТОЙ ШАБЛОН]')
        self.assertEqual(self.job['status'], 'await_script_edit')
        def apply(job, cfg, text):
            job['draft'] = {'title':'Validated fixture'}
        with patch.object(self.p.pipeline,'apply_edited_draft',side_effect=apply):
            self.p._accept_edit('corrected', {}, self.state, self.job)
        self.assertNotIn('manual_script',self.job)
        self.event('approve_script:j:2', button=True, cid='old')
        self.p._start_worker.assert_not_called()
        self.event('approve_script:j:3', button=True, cid='new')
        self.p._start_worker.assert_called_once()


del Controls
