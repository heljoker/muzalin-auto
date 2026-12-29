"""Single approved Short preview. No production worker, TTS or upload."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import pipeline
from common import load_config
from flux_stills import FreeAllowance, JobStills, MAX_JOB_IMAGES, RESERVE_NEURONS


PILOT_BUDGET = MAX_JOB_IMAGES * RESERVE_NEURONS
AUDIO = ('audio_manifest.json', 'narration.mp3')


class FluxSource(JobStills):
    """Reserve an attempt in the isolated run before requesting an image."""

    def __init__(self, output, *, account_id, token, verified_at, remaining, **transport):
        self.output = output
        self.reserved = 0
        allowance = FreeAllowance(account_id, verified_at, remaining, free_plan=True)
        super().__init__({'flux_stills': {'enabled': True, 'daily_image_neurons': PILOT_BUDGET}},
                         account_id=account_id, token=token, allowance=allowance,
                         reserve=self.reserve_attempt, **transport)

    def reserve_attempt(self, account, day, amount, budget, allowance):
        if (amount != RESERVE_NEURONS or budget != PILOT_BUDGET
                or self.reserved + amount > PILOT_BUDGET
                or allowance.remaining_neurons - self.reserved - amount < 1000):
            return False
        number = self.reserved // RESERVE_NEURONS + 1
        with (self.output / f'attempt-{number}.json').open('x', encoding='utf-8') as receipt:
            json.dump({'utc_day': day.isoformat(), 'reserved_neurons': amount}, receipt)
        self.reserved += amount
        return True


def render_preview(bundle, output, cfg, *, approved_job_sha, account_id, token,
                   verified_at, remaining, **transport):
    bundle, output = bundle.resolve(), output.resolve()
    approved = (bundle / 'job.json').read_bytes()
    if sha256(approved).hexdigest() != approved_job_sha:
        raise ValueError('Сценарий пробного запуска не совпадает с подтверждённым файлом')
    job = json.loads(approved)
    if job.get('kind') != 'short' or not job.get('id'):
        raise ValueError('Для пилота нужен один сохранённый Short')
    if not all((bundle / name).is_file() for name in AUDIO):
        raise ValueError('Для пилота нужны сохранённая озвучка и тайминги')
    if bundle == output or bundle in output.parents:
        raise ValueError('Входные материалы и результаты должны лежать отдельно')
    output.mkdir()  # Exclusive. An existing attempt is never reused or overwritten.
    work = output / 'render'
    work.mkdir()
    for name in AUDIO:
        shutil.copyfile(bundle / name, work / name)
    # Original scenario and TTS bytes stay in the immutable input bundle.
    source = FluxSource(output, account_id=account_id, token=token, verified_at=verified_at,
                        remaining=remaining, **transport)
    visual = dict(cfg.get('video_sources') or {}, brand_anime_only=True,
                  local_library_root=str(bundle / 'catalog'))
    cfg = dict(cfg, local_scene_cache=False, video_sources=visual)
    status = {'job_id': job['id'], 'status': 'started'}
    receipt = output / 'result.json'
    receipt.write_text(json.dumps(status), encoding='utf-8')
    # The pilot records only its own attempts and does not update repository usage.json.
    try:
        with patch.object(pipeline.build, 'increment_usage'):
            pipeline.render_draft(job, cfg, work, still_source=source)
    except (ValueError, RuntimeError, OSError) as exc:
        status.update(status='blocked', reason=source.failure or
                      (str(exc) if type(exc) is ValueError else 'render_failed'))
    else:
        status.update(status='preview_ready', preview='render/final.mp4')
    status['reserved_neurons'] = source.reserved
    receipt.write_text(json.dumps(status, ensure_ascii=False), encoding='utf-8')
    return status


def main():
    if (os.getenv('GITHUB_REF') != 'refs/heads/test/flux-anime-pilot'
            or os.getenv('GITHUB_RUN_ATTEMPT') != '1'
            or os.getenv('MUZALIN_FLUX_PILOT_APPROVED') != '1'):
        raise SystemExit('Пилот разрешён только в первой попытке изолированного тестового запуска')
    cli = argparse.ArgumentParser()
    cli.add_argument('bundle', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    now = datetime.now(timezone.utc)
    verified = datetime.fromisoformat(os.environ['MUZALIN_FLUX_PILOT_VERIFIED_AT'])
    if verified.tzinfo is None or not 0 <= (now-verified).total_seconds() <= 300:
        raise SystemExit('Нужна свежая отметка проверки Workers Free')
    status = render_preview(
        args.bundle, args.output, load_config(),
        approved_job_sha=os.environ['MUZALIN_FLUX_PILOT_JOB_SHA256'],
        account_id=os.environ['CLOUDFLARE_ACCOUNT_ID'], token=os.environ['CLOUDFLARE_API_TOKEN'],
        verified_at=verified, remaining=int(os.environ['MUZALIN_FLUX_PILOT_REMAINING']),
    )
    print(status['status'])
    return 0 if status['status'] == 'preview_ready' else 1


if __name__ == '__main__':
    raise SystemExit(main())
