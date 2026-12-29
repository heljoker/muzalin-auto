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


    def test_manual_edit_corrects_invalid_roles_and_visual_types(self):
        llm = pipeline.llm
        scene = lambda role, words: dict(role=role, narration=words,
                                         visual_query='device', visual_type='infographic')
        good = dict(title='Title', description='Description', keywords=list('abcde'),
                    tags=list('abcdefgh'), scenes=[
                        scene('opening_hook', '5 devices ' + 'word ' * 20),
                        scene('body', 'word ' * 20),
                        scene('body', 'word ' * 40),
                        scene('mid_hook', 'But why?'),
                        scene('body', 'word ' * 60),
                        scene('audience_question', 'What would you choose? Tell us in the comments.'),
                        scene('final_cta', 'Like, subscribe and share with friends.'),
                    ])
        bad = json.loads(json.dumps(good))
        bad['scenes'][1]['role'] = 'explanation'
        bad['scenes'][0]['visual_type'] = '3d'
        cfg = {'short': {'words_min':155, 'words_max':195}}
        provider = dict(name='openrouter', models=list(llm.OPENROUTER_MODELS),
                        key='fixture', base=llm.OPENROUTER_BASE)
        for drafts in ((bad, good), (bad, bad, bad)):
            responses = []
            for draft in drafts:
                response = Mock(status_code=200)
                response.json.return_value = {'choices':[{'message':{'content':json.dumps(draft)}}]}
                responses.append(response)
            job = {'id':'j', 'topic':{'kind':'evergreen'}, 'draft':{'title':'Before'}}
            with self.subTest(count=len(drafts)), patch.object(llm, 'active_providers', return_value=[provider]), \
                 patch.object(llm, '_blocked', {}), patch.object(llm, '_dead', set()), \
                 patch.object(llm, '_unavailable_models', set()), patch.object(llm, '_spend'), \
                 patch.object(llm, '_record_token_usage'), patch.object(pipeline.editorial, 'review', return_value=[]), \
                 patch.object(llm._session, 'post', side_effect=responses) as post:
                if len(drafts) == 2:
                    pipeline.apply_edited_draft(job, cfg, 'Author draft')
                    self.assertEqual(job['draft']['scenes'][1]['role'], 'body')
                else:
                    with self.assertRaisesRegex(llm.DraftRejected, 'scenes.role'):
                        pipeline.apply_edited_draft(job, cfg, 'Author draft')
                    self.assertEqual(job['draft'], {'title':'Before'})
                self.assertEqual(post.call_count, len(drafts))
                bodies = [call.kwargs['json'] for call in post.call_args_list]
                self.assertIn('opening_hook, body, mid_hook, audience_question, final_cta',
                              bodies[0]['messages'][0]['content'])
                self.assertIn('realistic, animated, infographic', bodies[0]['messages'][0]['content'])
                for body in bodies[1:]:
                    self.assertIn('Correct the previous draft failure:', body['messages'][0]['content'])
                    self.assertIn('scenes[0].visual_type', body['messages'][0]['content'])
                    self.assertIn('Author draft', body['messages'][0]['content'])
                    self.assertEqual(body['reasoning'], {'effort':'none'})
                    self.assertEqual(body['provider']['max_price'], dict(prompt=0, completion=0, request=0))


    def test_numeric_opening_evidence_matches_full_quantity(self):
        topic = {'kind':'news', 'source_url':'https://example.test'}
        cases = (
            ('Five hundred dollars', 'The price is $500.', True),
            ('500 dollars', 'The price is five hundred dollars.', True),
            ('499.99 dollars', 'The price is $499.99.', True),
            ('Four hundred ninety-nine point nine nine dollars', 'The price is $499.99.', True),
            ('1,200 devices', 'The lab tested twelve hundred devices.', True),
            ('1,200 devices', 'The lab tested one thousand two hundred devices.', True),
            ('Five hundred dollars', 'Five devices were sold.', False),
            ('500 dollars', 'The price is $499.99.', False),
            ('5 devices', 'Five hundred devices were tested.', False),
            ('5 devices', 'The value rose 5%.', False),
            ('Five percent', 'The value rose 5%.', True),
            ('500 dollars', 'The price is $1500.', False),
            ('50 dollars', 'The price is $50.99.', False),
        )
        for opening, source, allowed in cases:
            script = {'scenes':[{'narration': opening}]}
            context = ('SOURCE\n' + json.dumps({'article_text':source}), 'Use source only.')
            with self.subTest(opening=opening, source=source):
                if allowed:
                    pipeline._record_opening_evidence(script, topic, context)
                    self.assertIn('opening_evidence', script)
                else:
                    with self.assertRaises(ValueError):
                        pipeline._record_opening_evidence(script, topic, context)

    def test_manual_edit_retries_when_number_missing_from_source(self):
        llm = pipeline.llm
        scene = lambda role, words: dict(role=role, narration=words,
                                         visual_query='display', visual_type='infographic')
        good = dict(title='Display', description='Description', keywords=list('abcde'),
                    tags=list('abcdefgh'), scenes=[
                        scene('opening_hook', '16 inches ' + 'word ' * 20),
                        scene('body', 'word ' * 20),
                        scene('body', 'word ' * 40),
                        scene('mid_hook', 'But why?'),
                        scene('body', 'word ' * 60),
                        scene('audience_question', 'What would you choose? Tell us in the comments.'),
                        scene('final_cta', 'Like, subscribe and share with friends.'),
                    ])
        bad = json.loads(json.dumps(good))
        bad['scenes'][0]['narration'] = '500 dollars ' + 'word ' * 20
        cfg = {'short': {'words_min':155,'words_max':195}}
        topic = {'kind':'news', 'source_url':'https://example.test', 'source_date':'2026-12-29'}
        source = 'SOURCE\n' + json.dumps({'article_text':'The screen is 16 inches.'})
        provider = dict(name='openrouter', models=list(llm.OPENROUTER_MODELS),
                        key='fixture', base=llm.OPENROUTER_BASE)
        for drafts in ((bad, good), (bad, bad, bad)):
            responses = []
            for draft in drafts:
                response = Mock(status_code=200)
                response.json.return_value = {'choices':[{'message':{'content':json.dumps(draft)}}]}
                responses.append(response)
            job = {'id':'j', 'topic':topic, 'draft':{'title':'Before'}}
            with self.subTest(count=len(drafts)), patch.object(pipeline, 'news_context', return_value=(source,'Use source only.')) as fetch, \
                 patch.object(llm, 'active_providers', return_value=[provider]), \
                 patch.object(llm, '_blocked', {}), patch.object(llm, '_dead', set()), \
                 patch.object(llm, '_unavailable_models', set()), patch.object(llm, '_spend'), \
                 patch.object(llm, '_record_token_usage'), patch.object(pipeline.editorial, 'review', return_value=[]), \
                 patch.object(llm._session, 'post', side_effect=responses) as post:
                if len(drafts) == 2:
                    pipeline.apply_edited_draft(job, cfg, '500 dollars')
                    self.assertEqual(job['draft']['opening_evidence']['quantity'], '16')
                else:
                    with self.assertRaisesRegex(llm.DraftRejected, 'Число первого хука'):
                        pipeline.apply_edited_draft(job, cfg, '500 dollars')
                    self.assertEqual(job['draft'], {'title':'Before'})
                fetch.assert_called_once_with(topic)
                self.assertEqual(post.call_count, len(drafts))
                self.assertIn('The screen is 16 inches.', post.call_args_list[0].kwargs['json']['messages'][0]['content'])
                self.assertIn('Число первого хука', post.call_args_list[1].kwargs['json']['messages'][0]['content'])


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


    def test_rejected_edit_retained_with_retry_or_replacement(self):
        self.event('edit_script:j:2', button=True)
        self.event('first part')
        self.event('second part')
        with patch.object(self.p.pipeline, 'apply_edited_draft', side_effect=ValueError('invalid')) as apply:
            self.event('/done')
            self.assertEqual(apply.call_args.args[2], 'first part\nsecond part')
            self.assertEqual(self.job['edit_parts'], ['first part\nsecond part'])
            retry = self.p.tg.send.call_args.args[1][0][0]['callback_data']
            self.event(retry, button=True, cid='retry')
            self.assertEqual(apply.call_count, 2)
            self.assertEqual(apply.call_args.args[2], 'first part\nsecond part')
        self.event('replacement one')
        self.event('replacement two')
        self.assertEqual(self.job['edit_parts'], ['replacement one', 'replacement two'])
        self.assertNotIn('edit_rejected', self.job)
        with patch.object(self.p.pipeline, 'apply_edited_draft') as apply:
            self.event('/done')
            self.assertEqual(apply.call_args.args[2], 'replacement one\nreplacement two')
        self.assertEqual(self.job['status'], 'await_script_approval')
        self.assertNotIn('edit_parts', self.job)
        self.p._start_worker.assert_not_called()


del Controls
