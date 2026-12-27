import base64
from datetime import datetime, timezone
from io import BytesIO
import json
import unittest
from unittest.mock import MagicMock, Mock

from PIL import Image

from flux_stills import FreeAllowance, MODEL, SIZE, StillUnavailable, generate_still


class FluxTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {'flux_stills': {'enabled': True, 'daily_image_neurons': 4500}}
        self.account = 'a'*32
        self.allowance = FreeAllowance(self.account, datetime.now(timezone.utc), 105, True)
        self.reserve = Mock(return_value=True)
        self.post = MagicMock()
        self.response = self.post.return_value.__enter__.return_value
        self.response.status_code = 200
        self.response.headers = {'Content-Type': 'application/json'}

    def call(self, **changes):
        args = dict(account_id=self.account, token='mock', allowance=self.allowance,
                    reserve=self.reserve, post=self.post)
        args.update(changes)
        return generate_still('Optical mouse', self.cfg, **args)

    def image_response(self, size):
        image = BytesIO()
        Image.new('RGB', size).save(image, 'PNG')
        self.response.iter_content.return_value = [json.dumps(
            {'success': True, 'result': {'image': base64.b64encode(image.getvalue()).decode()}}).encode()]
        return image.getvalue()

    def test_fixed_request_and_valid_png(self):
        raw = self.image_response(SIZE)
        self.assertEqual(self.call(), (raw, 'image/png'))
        endpoint = self.post.call_args.args[0]
        self.assertEqual(endpoint, f'https://api.cloudflare.com/client/v4/accounts/{self.account}/ai/run/{MODEL}')
        self.assertEqual(self.post.call_args.kwargs['files']['width'], (None, '720'))
        self.assertFalse(self.post.call_args.kwargs['allow_redirects'])

    def test_disabled_and_unverified_never_contact_provider(self):
        with self.assertRaisesRegex(StillUnavailable, 'unverified'):
            self.call(allowance=None)
        self.cfg = {}
        with self.assertRaisesRegex(StillUnavailable, 'disabled'):
            self.call()
        self.reserve.assert_not_called()
        self.post.assert_not_called()

    def test_budget_reservation_denial(self):
        self.reserve.return_value = False
        with self.assertRaisesRegex(StillUnavailable, 'reservation_denied'):
            self.call()
        self.post.assert_not_called()

    def test_429_no_retry(self):
        self.response.status_code = 429
        with self.assertRaisesRegex(StillUnavailable, 'provider_http_429'):
            self.call()
        self.post.assert_called_once()
        self.reserve.assert_called_once()

    def test_wrong_dimensions_and_large_response(self):
        self.image_response((1,1))
        with self.assertRaisesRegex(StillUnavailable, 'invalid_image'):
            self.call()
        self.response.iter_content.return_value = [b'x'*(8*1024*1024+1)]
        with self.assertRaisesRegex(StillUnavailable, 'response_limit'):
            self.call()
