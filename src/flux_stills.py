"""Pinned Workers AI transport with a required external quota reservation."""
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from hashlib import sha256
import json
import re
from time import monotonic

from PIL import Image
import requests

MODEL = '@cf/black-forest-labs/flux-2-klein-4b'
SIZES = {'portrait': (720, 1280), 'landscape': (1280, 720)}
FREE_ACCOUNT_SHA256 = '7a66bfbcf3c2ec7841b9aa5b8b84fcb01209db3ec86fc35024c076de48305cab'
MAX_JOB_IMAGES = 6
SHARED_HEADROOM = 1000
RESERVE_NEURONS = 105
MAX_DAILY_NEURONS = 4500
MAX_RESPONSE = 8 * 1024 * 1024


class StillUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class FreeAllowance:
    account_id: str
    verified_at: datetime
    remaining_neurons: int
    free_plan: bool = False


def generate_still(prompt, cfg, *, account_id, token, allowance=None, orientation="portrait",
                   reserve=None, post=requests.post):
    """Return (decoded-image bytes, MIME). reserve must atomically reserve shared quota.

    The caller supplies fresh verified account evidence. Its durable reservation
    must cover all shared Workers AI usage and the image subbudget across workers.
    A failed or uncertain attempt still consumes the reservation.
    """
    options = cfg.get('flux_stills', {})
    if not isinstance(options, dict) or options.get('enabled') is not True:
        raise StillUnavailable('disabled')
    budget = options.get('daily_image_neurons')
    if type(budget) is not int or not RESERVE_NEURONS <= budget <= MAX_DAILY_NEURONS:
        raise StillUnavailable('invalid_image_budget')
    if not isinstance(account_id, str) or not re.fullmatch(r'[a-fA-F0-9]{32}', account_id) or not token:
        raise StillUnavailable('missing_credentials')
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 3000:
        raise StillUnavailable('invalid_prompt')
    if sha256(account_id.lower().encode()).hexdigest() != FREE_ACCOUNT_SHA256:
        raise StillUnavailable('account_not_pinned')
    size = SIZES.get(orientation)
    if not size:
        raise StillUnavailable('invalid_orientation')
    now = datetime.now(timezone.utc)
    if (not isinstance(allowance, FreeAllowance) or allowance.free_plan is not True
            or allowance.account_id != account_id
            or not isinstance(allowance.verified_at, datetime) or allowance.verified_at.utcoffset() is None
            or not 0 <= (now-allowance.verified_at).total_seconds() <= 300
            or allowance.verified_at.astimezone(timezone.utc).date() != now.date()
            or type(allowance.remaining_neurons) is not int
            or not RESERVE_NEURONS + SHARED_HEADROOM <= allowance.remaining_neurons <= 10_000 or not callable(reserve)):
        raise StillUnavailable('unverified_free_allowance')
    try:
        reserved = reserve(account_id, now.date(), RESERVE_NEURONS, budget, allowance)
    except Exception:
        raise StillUnavailable('reservation_unavailable') from None
    if reserved is not True:
        raise StillUnavailable('reservation_denied')

    endpoint = f'https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{MODEL}'
    fields = {'prompt': (None, prompt), 'width': (None, str(size[0])),
              'height': (None, str(size[1]))}
    deadline = monotonic() + 30
    try:
        with post(endpoint, headers={'Authorization': f'Bearer {token}'}, files=fields,
                  timeout=(5, 15), stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                raise StillUnavailable(f'provider_http_{response.status_code}')
            content_type = response.headers.get('Content-Type', '').split(';')[0].strip().lower()
            if content_type not in ('application/json', 'image/jpeg', 'image/png', 'image/webp'):
                raise StillUnavailable('unexpected_response_type')
            body = bytearray()
            for chunk in response.iter_content(65536):
                if len(body) + len(chunk) > MAX_RESPONSE or monotonic() > deadline:
                    raise StillUnavailable('response_limit')
                body.extend(chunk)
    except requests.RequestException:
        raise StillUnavailable('transport_failure') from None

    try:
        if content_type == 'application/json':
            payload = json.loads(body)
            if payload.get('success') is not True:
                raise ValueError
            image_bytes = base64.b64decode(payload['result']['image'], validate=True)
        else:
            image_bytes = bytes(body)
        with Image.open(BytesIO(image_bytes), formats=('PNG', 'JPEG', 'WEBP')) as image:
            mime = Image.MIME[image.format]
            if image.size != size or getattr(image, 'n_frames', 1) != 1:
                raise ValueError
            if content_type != 'application/json' and mime != content_type:
                raise ValueError
            image.load()
    except (ValueError, TypeError, KeyError, AttributeError, OSError, Image.DecompressionBombError):
        raise StillUnavailable('invalid_image_response') from None
    return image_bytes, mime

class JobStills:
    """One render only. No retries or credit for uncertain attempts."""

    def __init__(self, cfg, *, account_id, token, allowance, reserve, post=requests.post):
        self.cfg = cfg
        self.credentials = dict(account_id=account_id, token=token, allowance=allowance,
                                reserve=reserve, post=post)
        self.attempts = 0
        self.failure = None

    def __call__(self, prompt, orientation):
        if self.failure:
            raise StillUnavailable(self.failure)
        if self.attempts >= MAX_JOB_IMAGES:
            raise StillUnavailable('job_image_budget_exhausted')
        self.attempts += 1
        try:
            return generate_still(prompt, self.cfg, orientation=orientation, **self.credentials)
        except StillUnavailable as error:
            self.failure = str(error)
            raise
