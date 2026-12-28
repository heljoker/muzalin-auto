from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from llm import FREE_MODEL_ALLOWLIST, cloudflare_text_reservation


class CloudflareTextBudgetTests(unittest.TestCase):
    def test_review_bounds_match_supported_models(self):
        expected = {
            '@cf/openai/gpt-oss-120b': 8729,
            '@cf/openai/gpt-oss-20b': 3492,
        }
        self.assertEqual(set(expected), FREE_MODEL_ALLOWLIST['cloudflare'])
        for model, bound in expected.items():
            with self.subTest(model=model):
                self.assertEqual(cloudflare_text_reservation(model, allow_context_fallback=True), bound)

    def test_default_denies_even_known_models(self):
        for model in FREE_MODEL_ALLOWLIST['cloudflare']:
            self.assertIsNone(cloudflare_text_reservation(model))
            self.assertIsNone(cloudflare_text_reservation(model, allow_context_fallback=1))

    def test_unknown_or_malformed_models_deny_review_estimate(self):
        for model in ('@cf/openai/unknown', 'gpt-oss-20b', None, []):
            self.assertIsNone(cloudflare_text_reservation(model, allow_context_fallback=True))
