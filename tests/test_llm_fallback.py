import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

import llm


class MultiProviderFallbackTests(unittest.TestCase):
    def test_only_approved_free_providers_and_models_are_enabled(self):
        cfg = {'llm_providers': [
            {'name': 'cloudflare', 'free_tier_only': True,
             'key_env': 'CLOUDFLARE_API_TOKEN',
             'base_url': 'https://api.cloudflare.com/client/v4/accounts/${CLOUDFLARE_ACCOUNT_ID}/ai/v1',
             'models': ['@cf/openai/gpt-oss-120b', 'unapproved-model']},
            {'name': 'requesty', 'free_tier_only': True,
             'key_env': 'REQUESTY_API_KEY', 'base_url': 'https://router.requesty.ai/v1',
             'models': ['nvidia/nemotron-3.5-lightning-30b-a3b']},
            {'name': 'openrouter', 'free_tier_only': True,
             'key_env': 'OPENROUTER_API_KEY', 'base_url': 'https://openrouter.ai/api/v1',
             'models': ['openrouter/free']},
            {'name': 'sambanova', 'free_tier_only': True,
             'key_env': 'SAMBANOVA_API_KEY', 'base_url': 'https://api.sambanova.ai/v1',
             'models': ['gpt-oss-120b']},
        ]}
        with patch.dict(os.environ, {
            'CLOUDFLARE_API_TOKEN': 'cf-test',
            'CLOUDFLARE_ACCOUNT_ID': 'account-test',
            'REQUESTY_API_KEY': 'requesty-test',
            'OPENROUTER_API_KEY': 'router-test',
            'SAMBANOVA_API_KEY': 'samba-test',
        }):
            providers = llm.active_providers(cfg)
        self.assertEqual([p['name'] for p in providers],
                         ['cloudflare'])
        self.assertEqual(providers[0]['models'], ['@cf/openai/gpt-oss-120b'])
        self.assertEqual(
            providers[0]['base'],
            'https://api.cloudflare.com/client/v4/accounts/account-test/ai/v1',
        )

    def test_requesty_live_catalog_allows_only_zero_input_and_output_prices(self):
        provider = {
            'name': 'requesty',
            'key': 'requesty-test',
            'base': 'https://router.requesty.ai/v1',
            'models': [
                'nvidia/nemotron-3.5-lightning-30b-a3b',
            ],
        }
        response = Mock(status_code=200)
        response.json.return_value = {'data': [
            {'id': 'nvidia/nemotron-3.5-lightning-30b-a3b',
             'input_price': '0', 'output_price': '0'},
            {'id': 'paid/other-model', 'input_price': '0', 'output_price': '0'},
        ]}
        with patch.object(llm._session, 'get', return_value=response):
            models = llm._requesty_free_models(provider)
        self.assertEqual(models, ['nvidia/nemotron-3.5-lightning-30b-a3b'])

    def test_requesty_catalog_failure_fails_closed(self):
        provider = {
            'name': 'requesty',
            'key': 'requesty-test',
            'base': 'https://router.requesty.ai/v1',
            'models': ['nvidia/nemotron-3.5-lightning-30b-a3b'],
        }
        response = Mock(status_code=503, text='temporarily unavailable')
        with patch.object(llm._session, 'get', return_value=response):
            with self.assertRaises(RuntimeError):
                llm._requesty_free_models(provider)

    def test_successful_completion_is_parsed_before_validation(self):
        provider = {
            'name': 'cloudflare',
            'key': 'cf-test',
            'base': 'https://api.cloudflare.com/client/v4/accounts/account/ai/v1',
        }
        response = Mock(status_code=200)
        response.json.return_value = {
            'choices': [{
                'message': {'content': '{"ok": true, "value": 7}'},
                'finish_reason': 'stop',
            }]
        }
        with patch.object(llm, '_spent', return_value=0), \
             patch.object(llm, '_spend'), \
             patch.object(llm._session, 'post', return_value=response):
            result = llm._try_model(
                provider, '@cf/openai/gpt-oss-120b', 'prompt', 0.2, 200,
                check=lambda data: data.get('ok') is True,
            )
        self.assertEqual(result, {'ok': True, 'value': 7})

    def test_exhaustion_cannot_switch_to_opaque_upstream(self):
        import yaml
        from pathlib import Path
        cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "config.yaml").read_text())
        env = {p["key_env"]: "fixture" for p in cfg["llm_providers"]}
        env["CLOUDFLARE_ACCOUNT_ID"] = "test"
        with patch.dict(os.environ, env), patch.object(llm, "_spent", return_value=999), patch.object(llm._session, "post") as post:
            self.assertEqual([p["name"] for p in llm.active_providers(cfg)], ["cloudflare", "openrouter"])
            with self.assertRaises(RuntimeError):
                llm.ask_json("fixture", cfg)
            post.assert_not_called()
            cfg["llm_providers"][0]["base_url"] = "https://example.test/ai/v1"
            self.assertEqual([p["name"] for p in llm.active_providers(cfg)], ["openrouter"])

    def test_reasoning_is_enabled_for_cloudflare_and_requesty(self):
        expected = {'ok': True}
        cases = [
            ({'name': 'cloudflare', 'key': 'cf-test', 'base': 'https://example.test/v1'},
             '@cf/openai/gpt-oss-120b', {'reasoning_effort': 'high'}),
            ({'name': 'requesty', 'key': 'rq-test', 'base': 'https://example.test/v1'},
             'nvidia/nemotron-3.5-lightning-30b-a3b',
             {'chat_template_kwargs': {'enable_thinking': True}}),
            ({'name': 'openrouter', 'key': 'or-test', 'base': 'https://example.test/v1'},
             'openrouter/free',
             {'chat_template_kwargs': {'enable_thinking': False},
              'reasoning': {'effort': 'none'}}),
        ]
        for provider, model, expected_params in cases:
            with self.subTest(provider=provider['name']):
                response = Mock(status_code=200)
                response.json.return_value = {
                    'choices': [{'message': {'content': '{"ok": true}'}, 'finish_reason': 'stop'}]
                }
                with patch.object(llm, '_spent', return_value=0), \
                     patch.object(llm, '_spend'), \
                     patch.object(llm._session, 'post', return_value=response) as post:
                    result = llm._try_model(provider, model, 'prompt', 0.2, 12000, None)
                self.assertEqual(result, expected)
                sent_body = post.call_args.kwargs['json']
                for key, value in expected_params.items():
                    self.assertEqual(sent_body.get(key), value)
                self.assertEqual(sent_body.get('max_tokens'), 12000)
                self.assertEqual(sent_body.get('response_format'), {'type': 'json_object'})


    def test_json_mode_falls_back_when_provider_rejects_response_format(self):
        provider = {'name': 'cloudflare', 'key': 'cf-test', 'base': 'https://example.test/v1'}
        rejected = Mock(status_code=400, text='response_format json_object is not supported')
        accepted = Mock(status_code=200)
        accepted.json.return_value = {'choices': [{'message': {'content': '{\"ok\": true}'}, 'finish_reason': 'stop'}]}
        with patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'), \
             patch.object(llm._session, 'post', side_effect=[rejected, accepted]) as post:
            result = llm._try_model(provider, '@cf/openai/gpt-oss-120b', 'prompt', 0.2, 12000, None)
        self.assertEqual(result, {'ok': True})
        self.assertEqual(post.call_args_list[0].kwargs['json']['response_format'], {'type': 'json_object'})
        self.assertNotIn('response_format', post.call_args_list[1].kwargs['json'])


    def test_invalid_reasoning_json_retries_same_model_without_reasoning(self):
        provider = {'name': 'cloudflare', 'key': 'cf-test', 'base': 'https://example.test/v1'}
        invalid = Mock(status_code=200)
        invalid.json.return_value = {
            'choices': [{'message': {'content': '{"wrong": true}'}, 'finish_reason': 'stop'}]
        }
        accepted = Mock(status_code=200)
        accepted.json.return_value = {
            'choices': [{'message': {'content': '{\"ok\": true}'}, 'finish_reason': 'stop'}]
        }
        with patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'), \
             patch.object(llm, '_record_token_usage'), \
             patch.object(llm._session, 'post', side_effect=[invalid, accepted]) as post:
            result = llm._try_model(
                provider, '@cf/openai/gpt-oss-120b', 'prompt', 0.2, 12000,
                check=lambda data: data.get('ok') is True,
            )
        self.assertEqual(result, {'ok': True})
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args_list[0].kwargs['json']['reasoning_effort'], 'high')
        self.assertNotIn('reasoning_effort', post.call_args_list[1].kwargs['json'])
        self.assertEqual(post.call_args_list[1].kwargs['json']['response_format'], {'type': 'json_object'})


    def test_invalid_structured_output_is_repaired_with_exact_feedback(self):
        provider = {'name': 'cloudflare', 'key': 'cf-test', 'base': 'https://example.test/v1'}
        invalid = Mock(status_code=200)
        invalid.json.return_value = {
            'choices': [{'message': {'content': '{"wrong": true}'}, 'finish_reason': 'stop'}]
        }
        accepted = Mock(status_code=200)
        accepted.json.return_value = {
            'choices': [{'message': {'content': '{"ok": true}'}, 'finish_reason': 'stop'}]
        }
        with patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'), \
             patch.object(llm, '_record_token_usage'), \
             patch.object(llm._session, 'post', side_effect=[invalid, accepted]) as post:
            result = llm._try_model(
                provider, '@cf/openai/gpt-oss-120b', 'original prompt', 0.2, 12000,
                check=lambda data: ['missing required key: ok'] if data.get('ok') is not True else True,
            )
        self.assertEqual(result, {'ok': True})
        self.assertEqual(post.call_count, 2)
        first = post.call_args_list[0].kwargs['json']
        second = post.call_args_list[1].kwargs['json']
        self.assertEqual(first['reasoning_effort'], 'high')
        self.assertNotIn('reasoning_effort', second)
        self.assertIn('missing required key: ok', second['messages'][0]['content'])
        self.assertIn('CORRECTION REQUIRED', second['messages'][0]['content'])
        self.assertIn('wrong', second['messages'][0]['content'])

    def test_nonempty_truncated_response_is_rejected_and_repaired(self):
        provider = {'name': 'openrouter', 'key': 'or-test', 'base': 'https://example.test/v1'}
        truncated = Mock(status_code=200)
        truncated.json.return_value = {
            'choices': [{'message': {'content': '{"ok": true}'}, 'finish_reason': 'length'}]
        }
        accepted = Mock(status_code=200)
        accepted.json.return_value = {
            'choices': [{'message': {'content': '{"ok": true}'}, 'finish_reason': 'stop'}]
        }
        with patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'), \
             patch.object(llm, '_record_token_usage'), \
             patch.object(llm._session, 'post', side_effect=[truncated, accepted]) as post:
            result = llm._try_model(
                provider, 'openrouter/free', 'original prompt', 0.2, 12000,
                check=lambda data: data.get('ok') is True,
            )
        self.assertEqual(result, {'ok': True})
        self.assertEqual(post.call_count, 2)
        self.assertIn('ответ обрезан лимитом генерации', post.call_args_list[1].kwargs['json']['messages'][0]['content'])

    def test_provider_usage_is_recorded_per_model(self):
        import json
        import tempfile
        from pathlib import Path
        provider = {'name': 'cloudflare', 'key': 'cf-test', 'base': 'https://example.test/v1'}
        response = Mock(status_code=200)
        response.json.return_value = {
            'id': 'generation-123',
            'usage': {
                'prompt_tokens': 120,
                'completion_tokens': 800,
                'total_tokens': 920,
                'completion_tokens_details': {'reasoning_tokens': 300},
            },
            'choices': [{'message': {'content': '{"ok": true}'}, 'finish_reason': 'stop'}],
        }
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(llm, 'USAGE_FILE', Path(tmp) / 'usage.json'),
              patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'),
              patch.object(llm._session, 'post', return_value=response)):
            llm._try_model(provider, '@cf/openai/gpt-oss-120b', 'prompt', 0.2, 12000, None)
            usage = json.loads(llm.USAGE_FILE.read_text(encoding='utf-8'))
        item = usage['token_usage']['cloudflare/@cf/openai/gpt-oss-120b']
        self.assertEqual(item['requests'], 1)
        self.assertEqual(item['prompt_tokens'], 120)
        self.assertEqual(item['completion_tokens'], 800)
        self.assertEqual(item['total_tokens'], 920)
        self.assertEqual(item['reasoning_tokens'], 300)



    def test_reasoning_budget_exhaustion_retries_same_model_without_thinking(self):
        provider = {'name': 'requesty', 'key': 'rq-test', 'base': 'https://example.test/v1'}
        exhausted = Mock(status_code=200)
        exhausted.json.return_value = {
            'id': 'reasoning-exhausted',
            'usage': {'completion_tokens_details': {'reasoning_tokens': 6000}},
            'choices': [{'message': {'content': ''}, 'finish_reason': 'length'}],
        }
        accepted = Mock(status_code=200)
        accepted.json.return_value = {
            'id': 'direct-answer',
            'choices': [{'message': {'content': '{\"ok\": true}'}, 'finish_reason': 'stop'}],
        }
        with patch.object(llm, '_spent', return_value=0), \
             patch.object(llm, '_spend'), \
             patch.object(llm, '_record_token_usage'), \
             patch.object(llm._session, 'post', side_effect=[exhausted, accepted]) as post:
            result = llm._try_model(
                provider, 'nvidia/nemotron-3.5-lightning-30b-a3b', 'prompt', 0.2, 12000,
                check=lambda data: data.get('ok') is True,
            )
        self.assertEqual(result, {'ok': True})
        first = post.call_args_list[0].kwargs['json']
        second = post.call_args_list[1].kwargs['json']
        self.assertEqual(first['chat_template_kwargs'], {'enable_thinking': True})
        self.assertEqual(second['chat_template_kwargs'], {'enable_thinking': False})
        self.assertEqual(second['max_tokens'], 12000)

    def test_cloudflare_reasoning_budget_exhaustion_retries_without_effort_flag(self):
        provider = {'name': 'cloudflare', 'key': 'cf-test', 'base': 'https://example.test/v1'}
        exhausted = Mock(status_code=200)
        exhausted.json.return_value = {
            'choices': [{'message': {'content': ''}, 'finish_reason': 'length'}],
        }
        accepted = Mock(status_code=200)
        accepted.json.return_value = {
            'choices': [{'message': {'content': '{\"ok\": true}'}, 'finish_reason': 'stop'}],
        }
        with patch.object(llm, '_spent', return_value=0), \
             patch.object(llm, '_spend'), \
             patch.object(llm, '_record_token_usage'), \
             patch.object(llm._session, 'post', side_effect=[exhausted, accepted]) as post:
            result = llm._try_model(
                provider, '@cf/openai/gpt-oss-120b', 'prompt', 0.2, 12000,
                check=lambda data: data.get('ok') is True,
            )
        self.assertEqual(result, {'ok': True})
        self.assertEqual(post.call_args_list[0].kwargs['json']['reasoning_effort'], 'high')
        self.assertNotIn('reasoning_effort', post.call_args_list[1].kwargs['json'])

if __name__ == '__main__':
    unittest.main()

class PinnedReserveTests(unittest.TestCase):
    def setUp(self):
        import yaml
        self.cfg = yaml.safe_load((ROOT / 'config.yaml').read_text())
        self.reserve = self.cfg['llm_providers'][-1]
        unavailable = patch.object(llm, '_unavailable_models', set())
        unavailable.start()
        self.addCleanup(unavailable.stop)
        env = patch.dict(os.environ, {'CLOUDFLARE_API_TOKEN': 'fixture',
                                     'CLOUDFLARE_ACCOUNT_ID': 'fixture',
                                     'OPENROUTER_API_KEY': 'fixture'}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_daily_429_switches_and_next_chapter_stays_on_reserve(self):
        limited = Mock(status_code=429, text='Daily free allocation of 10000 neurons exhausted',
                       headers={})
        ok = Mock(status_code=200)
        ok.json.return_value = {'choices': [{'message': {'content': '{"ok": true}'}}]}
        with patch.object(llm, '_blocked', {}), patch.object(llm, '_dead', set()), \
             patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'), \
             patch.object(llm._session, 'post', side_effect=[limited, Mock(status_code=404), ok, ok]) as post:
            for chapter in ('Long chapter 1', 'Long chapter 2'):
                self.assertEqual(llm.ask_json(chapter, self.cfg), {'ok': True})
        self.assertIn('api.cloudflare.com', post.call_args_list[0].args[0])
        first = post.call_args_list[1].kwargs['json']
        self.assertEqual(first['model'], 'nvidia/nemotron-3.5-super-vl:free')
        for call in post.call_args_list[2:]:
            self.assertEqual(call.args[0], 'https://openrouter.ai/api/v1/chat/completions')
            self.assertFalse(call.kwargs['allow_redirects'])
            body = call.kwargs['json']
            self.assertEqual(body['model'], 'nvidia/nemotron-3.5-lightning:free')
            self.assertEqual(body['provider']['max_price'], dict(prompt=0, completion=0, request=0))
            self.assertIn('groq', body['provider']['ignore'])
            self.assertFalse({'models', 'plugins', 'tools'} & body.keys())

    def test_bad_reserve_configuration_and_redirect_fail_closed(self):
        original = self.reserve.copy()
        for overrides in ({'base_url': 'https://openrouter.ai.example.test/api/v1'},
                          {'key_env': 'CLOUDFLARE_API_TOKEN'},
                          {'models': ['openai/gpt-oss-120b']},
                          {'models': ['nvidia/nemotron-3.5-super-vl:free', 'openrouter/free']}):
            self.reserve.update(original, **overrides)
            self.assertEqual([p['name'] for p in llm.active_providers(self.cfg)], ['cloudflare'])
        self.reserve.update(original)
        with patch.dict(os.environ, {'CLOUDFLARE_API_TOKEN': ''}), \
             patch.object(llm, '_dead', set()), patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'), \
             patch.object(llm._session, 'post', return_value=Mock(status_code=302)) as post:
            with self.assertRaisesRegex(RuntimeError, 'HTTP 302'):
                llm.ask_json('Restart Long', self.cfg)
            post.assert_called_once()
            self.assertFalse(post.call_args.kwargs['allow_redirects'])

    def test_restarted_long_draft_worker_uses_reserve_for_outline_and_chapters(self):
        import json
        from tempfile import TemporaryDirectory

        def reply(data):
            response = Mock(status_code=200)
            response.json.return_value = {'choices': [{'message': {'content': json.dumps(data)}}]}
            return response

        outline = dict(title='Smart Home Hubs', description='Fixture',
                       keywords=[f'keyword {i}' for i in range(5)],
                       tags=[f'tag {i}' for i in range(8)],
                       chapters=[dict(title=f'Chapter {i}', goal='Explain') for i in range(6)])
        roles = [['opening_hook', 'body', 'body'], ['body'] * 3, ['body'] * 3,
                 ['mid_hook', 'body', 'body'], ['body'] * 3,
                 ['body', 'audience_question', 'final_cta']]
        spoken = {'opening_hook': '3 devices?', 'audience_question': 'Which hub? Tell us in the comments.',
                  'final_cta': 'Like, subscribe, and share with your friends.'}
        chapters = [reply({'paragraphs': [
            dict(role=role, narration=spoken.get(role, f'{i} {role}'),
                 visual_query='smart home hub') for role in chapter
        ]}) for i, chapter in enumerate(roles)]
        limited = Mock(status_code=429, text='Daily free allocation of 10000 neurons exhausted',
                       headers={})
        job = dict(id='restart-fixture', kind='long',
                   topic=dict(title='Smart Home Hubs', angle='Local radios'))
        with TemporaryDirectory() as tmp, patch.dict(sys.modules, {'tts': Mock(), 'yt': Mock()}):
            import worker
            import long_form
            with patch('private_worker.snapshot', return_value=job), patch.dict(os.environ, WORKER_MODE='draft', WORKER_REQUEST_ID='a'*32), \
                 patch.object(worker.common, 'ROOT', Path(tmp)), \
                 patch.object(worker.common, 'apply_usage_baseline'), \
                 patch.object(worker.common, 'load_config', return_value=self.cfg), \
                 patch.object(long_form.editorial, 'review', return_value=[]), \
                 patch.object(llm, '_blocked', {}), patch.object(llm, '_dead', set()), \
                 patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'), \
                 patch.object(llm._session, 'post', side_effect=[limited, Mock(status_code=404), reply(outline), *chapters]) as post:
                worker.main()
            result = json.loads((Path(tmp) / 'worker-output' / 'result.json').read_text())
        self.assertTrue(result['ok'])
        self.assertEqual(len(result['job']['draft']['chapters']), 6)
        self.assertEqual(post.call_count, 9)
        self.assertTrue(all(call.kwargs['json']['model'] == 'nvidia/nemotron-3.5-lightning:free'
                            for call in post.call_args_list[2:]))

    def test_account_limits_stop_before_next_model(self):
        for code in (402, 429):
            with self.subTest(code=code), patch.dict(os.environ, {'CLOUDFLARE_API_TOKEN': ''}), \
                 patch.object(llm, '_dead', set()), patch.object(llm, '_blocked', {}), \
                 patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'), \
                 patch.object(llm._session, 'post', return_value=Mock(
                     status_code=code, text='free quota exhausted', headers={})) as post:
                with self.assertRaisesRegex(RuntimeError, f'HTTP {code}'):
                    llm.ask_json('fixture', self.cfg)
                with self.assertRaises(RuntimeError):
                    llm.ask_json('next chapter', self.cfg)
                post.assert_called_once()

    def test_upstream_429_skips_only_that_model(self):
        limited = Mock(status_code=429, text='Provider returned error', headers={})
        limited.json.return_value = {'error': {'code': 429, 'message': 'Provider returned error',
                                                'metadata': {'provider_name': 'NVIDIA'}}}
        ok = Mock(status_code=200)
        ok.json.return_value = {'choices': [{'message': {'content': '{"ok": true}'}}]}
        with patch.dict(os.environ, {'CLOUDFLARE_API_TOKEN': ''}), \
             patch.object(llm, '_blocked', {}), patch.object(llm, '_dead', set()), \
             patch.object(llm, '_spent', return_value=0), patch.object(llm, '_spend'), \
             patch.object(llm._session, 'post', side_effect=[limited, ok, ok]) as post:
            self.assertEqual(llm.ask_json('fixture', self.cfg), {'ok': True})
            self.assertEqual(llm.ask_json('next chapter', self.cfg), {'ok': True})
        self.assertEqual([call.kwargs['json']['model'] for call in post.call_args_list],
                         ['nvidia/nemotron-3.5-super-vl:free',
                          'nvidia/nemotron-3.5-lightning:free',
                          'nvidia/nemotron-3.5-lightning:free'])


class LightweightTopicTests(unittest.TestCase):
    def test_reasoning_exhaustion_retries_once_without_changing_free_route(self):
        exhausted = Mock(status_code=200)
        exhausted.json.return_value = {
            'choices': [{'message': {'content': ''}, 'finish_reason': 'length'}],
            'usage': {'completion_tokens': 1000, 'completion_tokens_details': {'reasoning_tokens': 1000}},
        }
        success = Mock(status_code=200)
        success.json.return_value = {'choices': [{'message': {'content': '{"duplicates":[4]}'}}]}
        for model in llm.OPENROUTER_MODELS:
            with self.subTest(model=model), patch.object(llm, '_spend'), \
                 patch.object(llm, '_record_token_usage'), \
                 patch.object(llm._session, 'post', side_effect=[exhausted, success]) as post:
                route = {'name': 'openrouter', 'key': 'fixture', 'base': llm.OPENROUTER_BASE,
                         '_topic_retry': []}
                self.assertEqual(llm._try_model(route, model, 'check duplicates', 0, 1000, None),
                                 {'duplicates': [4]})
                bodies = [call.kwargs['json'] for call in post.call_args_list]
                self.assertEqual([body['max_tokens'] for body in bodies], [1000, 2000])
                for body in bodies:
                    self.assertEqual(body['reasoning'], {'effort': 'none'})
                    self.assertEqual(body['chat_template_kwargs'], {'enable_thinking': False})
                    self.assertEqual(body['provider']['max_price'], {'prompt': 0, 'completion': 0, 'request': 0})
