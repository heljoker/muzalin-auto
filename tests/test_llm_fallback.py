import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

import llm


class MultiProviderFallbackTests(unittest.TestCase):
    def test_sambanova_is_first_and_only_allowlisted_model_is_enabled(self):
        cfg = {'llm_providers': [
            {'name': 'sambanova', 'free_tier_only': True,
             'key_env': 'SAMBANOVA_API_KEY', 'base_url': 'https://api.sambanova.ai/v1',
             'models': ['gpt-oss-120b', 'unapproved-model']},
            {'name': 'openrouter', 'free_tier_only': True,
             'key_env': 'OPENROUTER_API_KEY', 'base_url': 'https://openrouter.ai/api/v1',
             'models': ['openrouter/free']},
        ]}
        with patch.dict(os.environ, {
            'SAMBANOVA_API_KEY': 'samba-test',
            'OPENROUTER_API_KEY': 'router-test',
        }):
            providers = llm.active_providers(cfg)
        self.assertEqual([p['name'] for p in providers], ['sambanova', 'openrouter'])
        self.assertEqual(providers[0]['models'], ['gpt-oss-120b'])
        self.assertEqual(providers[0]['base'], 'https://api.sambanova.ai/v1')

    def test_successful_completion_is_parsed_before_validation(self):
        provider = {
            'name': 'sambanova',
            'key': 'samba-test',
            'base': 'https://api.sambanova.ai/v1',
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
                provider, 'gpt-oss-120b', 'prompt', 0.2, 200,
                check=lambda data: data.get('ok') is True,
            )
        self.assertEqual(result, {'ok': True, 'value': 7})

    def test_exhausted_primary_daily_cap_falls_through_to_reserve(self):
        cfg = {'llm_providers': [
            {'name': 'sambanova', 'free_tier_only': True,
             'key_env': 'SAMBANOVA_API_KEY', 'base_url': 'https://api.sambanova.ai/v1',
             'models': ['gpt-oss-120b'], 'daily_cap': 18},
            {'name': 'openrouter', 'free_tier_only': True,
             'key_env': 'OPENROUTER_API_KEY', 'base_url': 'https://openrouter.ai/api/v1',
             'models': ['openrouter/free'], 'daily_cap': 40},
        ]}
        expected = {'ok': True}
        original_ask_provider = llm._ask_provider

        def provider_call(provider, *args, **kwargs):
            if provider['name'] == 'sambanova':
                # Exercise the real daily-cap guard without issuing an HTTP request.
                return original_ask_provider(provider, *args, **kwargs)
            return expected

        with patch.dict(os.environ, {
            'SAMBANOVA_API_KEY': 'samba-test',
            'OPENROUTER_API_KEY': 'router-test',
        }), patch.object(llm, '_spent', side_effect=lambda name: 18 if name == 'sambanova' else 0), \
             patch.object(llm._session, 'post') as post, \
             patch.object(llm, '_ask_provider', side_effect=provider_call) as ask:
            result = llm.ask_json('prompt', cfg, check=lambda data: data.get('ok'))
        self.assertEqual(result, expected)
        self.assertEqual([call.args[0]['name'] for call in ask.call_args_list],
                         ['sambanova', 'openrouter'])
        post.assert_not_called()

    def test_request_failure_on_primary_uses_next_provider(self):
        cfg = {'llm_providers': [
            {'name': 'sambanova', 'free_tier_only': True,
             'key_env': 'SAMBANOVA_API_KEY', 'base_url': 'https://api.sambanova.ai/v1',
             'models': ['gpt-oss-120b']},
            {'name': 'openrouter', 'free_tier_only': True,
             'key_env': 'OPENROUTER_API_KEY', 'base_url': 'https://openrouter.ai/api/v1',
             'models': ['openrouter/free']},
        ]}
        expected = {'ok': True}
        with patch.dict(os.environ, {
            'SAMBANOVA_API_KEY': 'samba-test',
            'OPENROUTER_API_KEY': 'router-test',
        }), patch.object(llm, '_ask_provider',
                         side_effect=[RuntimeError('daily quota exhausted'), expected]) as ask:
            result = llm.ask_json('prompt', cfg, check=lambda data: data.get('ok'))
        self.assertEqual(result, expected)
        self.assertEqual([call.args[0]['name'] for call in ask.call_args_list],
                         ['sambanova', 'openrouter'])


if __name__ == '__main__':
    unittest.main()
