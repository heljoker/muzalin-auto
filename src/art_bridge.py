"""Private, content-addressed handoff between the voice worker and ImageGen."""
import base64
from hashlib import file_digest as hash_file, sha256
import json
import os
import re
from time import monotonic
from urllib.parse import urlencode

import requests

CONTROL_BYTES = 512 * 1024
MAX_ASSET_BYTES = 32 * 1024**2
ASSET_PART_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 256 * 1024**2
SHA = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')
NAME = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9._-]{0,120}\.(?:mp4|png)')


def asset_part_name(name, index):
    return f'{name}.part{index:03d}'


class BridgeError(RuntimeError):
    pass


class DuplicateBaseError(BridgeError):
    def __init__(self, shots):
        self.shots = shots
        self.repair_ref = self.repair_receipt = None
        super().__init__('CATALOG_DUPLICATE_BASE: ' + ', '.join(map(str, shots)))


def validate_unique_bases(beats, clips, *, changed=()):
    # Match build._search_assets: only an approved mechanism can share a plate
    # with another mechanism. IDs and filenames cannot make identical bytes unique.
    from motion_director import RIGS
    from short_visual_standard import INSERTS
    seen, duplicates = {}, []
    rows = list(enumerate(zip(beats, clips, strict=True), 1))
    for number, (beat, clip) in sorted(rows, key=lambda row: row[0] in changed):
        rig = beat.get('rig') or {}
        group = (rig.get('type'), beat.get('background_group') or rig.get('type')) if (
            beat['kind'] == 'mechanism' and rig.get('type') in (*RIGS, *INSERTS, 'float_switch')
            and clip['motion']['caption_zone'] == 'bottom') else None
        hashed = clip['sha256']
        if hashed in seen:
            if group is None or group != seen[hashed]:
                duplicates.append(number)
        else:
            seen[hashed] = group
    if duplicates:
        raise DuplicateBaseError(sorted(duplicates))


def direction_edits(answer, smart):
    edits = answer.get('edits')
    if 'staging' not in answer:
        return edits
    staging = answer['staging']
    if (not smart or not isinstance(staging, list)
            or not all(isinstance(item, dict) and set(item) == {'shot', 'kind', 'subject', 'action'}
                       for item in staging)
            or canonical(edits) != canonical([{'shot': row['shot'], 'kind': row['kind']} for row in staging])):
        raise BridgeError('SHOT_MOTION_MISMATCH')
    return staging


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')


def digest(value):
    return sha256(canonical(value)).hexdigest()


def bind_rejected_response(error, key, response):
    try:
        error.response_revision = digest(response)
    except (ValueError, TypeError):
        return
    error.response_key = key


def draft_id(job):
    return sha256(json.dumps([job.get('kind'), job.get('script_revision'), job['draft']],
                             sort_keys=True).encode()).hexdigest()


def file_digest(path):
    with path.open('rb') as stream:
        return hash_file(stream, 'sha256').hexdigest()


def cancellation(job_id, draft):
    return {'version': 1, 'job_id': job_id, 'draft_id': draft, 'status': 'cancelled'}


def cancellation_path(marker):
    return '/contents/cancellations/' + digest(marker) + '/cancel.json'


def enabled(cfg):
    visual = cfg.get('video_sources') or {}
    return (cfg.get('art_bridge_repo') is not None and isinstance(visual, dict)
            and visual.get('semantic_motion') is True
            and visual.get('brand_anime_only') is True and visual.get('anime_renderer') == 'remotion')


def sha_ok(value, pattern=SHA):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def pointer_ok(ref, job_id, draft_id, run_id):
    return (isinstance(ref, dict) and sha_ok(ref.get('key')) and sha_ok(ref.get('digest'))
            and ref.get('job_id') == job_id and ref.get('draft_id') == draft_id
            and type(ref.get('voice_run_id')) is int and ref['voice_run_id'] == run_id)


class Bridge:
    def __init__(self, cfg, *, session=None, token=None):
        repo = cfg.get('art_bridge_repo')
        token = os.getenv('ART_BRIDGE_TOKEN') if token is None else token
        if (not isinstance(repo, str) or not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', repo)
                or repo.partition('/')[2] in ('.', '..')
                or repo.casefold() in ('heljoker/muzalin-auto', 'heljoker/codex-workspace') or not token):
            raise BridgeError('Нужен выделенный приватный art bridge и отдельный ART_BRIDGE_TOKEN')
        self.event_branch = cfg.get('studio_event_branch')
        self.url = 'https://api.github.com/repos/' + repo
        self.session = session or requests.Session()
        self.headers = {'Authorization': 'Bearer ' + token, 'X-GitHub-Api-Version': '2022-11-28'}
        info = self._json('', limit=CONTROL_BYTES)
        if not isinstance(info, dict) or info.get('private') is not True or info.get('visibility') != 'private':
            raise BridgeError('Art bridge должен оставаться приватным')

    def _call(self, path, limit, *, method='GET', raw=False, payload=None, ref=None, missing=False):
        deadline = monotonic()+35
        try:
            with self.session.request(method, self.url + path, headers={
                    **self.headers, 'Accept': 'application/vnd.github.raw+json' if raw
                    else 'application/vnd.github+json'}, params={'ref': ref} if ref else None,
                    json=payload, timeout=(3, 10), allow_redirects=False, stream=True) as response:
                if response.status_code == 404 and missing:
                    return None
                if method == 'PUT' and response.status_code in (409, 422):
                    return False
                if response.status_code not in (200, 201):
                    raise BridgeError('Art bridge HTTP ' + str(response.status_code))
                body = bytearray()
                for chunk in response.iter_content(65536):
                    if monotonic() > deadline:
                        raise BridgeError('Art bridge временно недоступен')
                    if len(body) + len(chunk) > limit:
                        raise BridgeError('Превышен допустимый размер art bridge')
                    body.extend(chunk)
                return bytes(body)
        except requests.RequestException:
            raise BridgeError('Art bridge временно недоступен') from None

    def _json(self, path, **kwargs):
        data = self._call(path, **kwargs)
        try:
            return json.loads(data) if data is not None else None
        except (UnicodeError, ValueError):
            raise BridgeError('Некорректный формат art bridge') from None

    @staticmethod
    def _path(key, name):
        if not sha_ok(key):
            raise BridgeError('Некорректный идентификатор art bridge')
        return '/contents/queue/' + key + '/' + name

    def notify(self, stage, key, revision=None, *, retry_from=None, replay=False):
        """Signal only. Immutable inputs and all replies stay on the private default branch."""
        if not self.event_branch:
            return
        if stage not in ('editor','motion','layers') or not sha_ok(key):
            raise BridgeError('SIGNAL_INVALID')
        path = '/contents/signal.json'
        signal = dict(version=1, stage=stage, key=key, revision=revision)
        current = self._json(path, limit=CONTROL_BYTES, ref=self.event_branch)
        previous = json.loads(base64.b64decode(current['content']))
        previous_signal = {k: previous.get(k) for k in signal}
        if replay:
            if previous_signal == signal:
                if previous.get('delivery_attempt') == 2:
                    return False
                signal['delivery_attempt'] = 2
            elif not (stage == 'layers' and sha_ok(revision, COMMIT) and retry_from == {None, revision}
                      and previous.get('revision') is None):
                return False
        elif previous_signal == signal:
            return False
        if retry_from is not None:
            if (previous.get('key') != key or previous.get('stage') != stage
                    or previous.get('version') != 1):
                return False
            prior = previous.get('revision')
            if prior not in retry_from:
                return False
        encoded = base64.b64encode(canonical(signal)).decode()
        if not self._call(path, CONTROL_BYTES, method='PUT', payload=dict(
                branch=self.event_branch, sha=current['sha'], content=encoded, message='Studio event '+stage)):
            raise BridgeError('SIGNAL_CONFLICT')
        return True

    def replay_layers(self, ref):
        """One replay for the exact signal, including a completed control sample.
        Never reset a newer job, an unfinished sample or a rejected response.
        """
        key = ref['key']
        sample = self._json(self._path(key, 'sample.json'), limit=CONTROL_BYTES, raw=True, missing=True)
        if sample is None:
            return self.notify('layers', key, retry_from={None}, replay=True)
        if (not isinstance(sample, dict) or sample.get('request_digest') != ref['digest']
                or not sha_ok(sample.get('commit'), COMMIT)):
            raise BridgeError('SAMPLE_VERSION_INVALID')
        revision = sample['commit']
        root = self._path(key, 'samples/' + revision + '/')
        failure = self._json(root + 'failed.json', limit=CONTROL_BYTES, raw=True, missing=True)
        if failure is not None:
            raise BridgeError('SAMPLE_RENDER_FAILED')
        # GitHub contents metadata, not the potentially large MP4 itself.
        movie = self._json(root + 'control.mp4', limit=2 * 1024**2, missing=True)
        if movie is None:
            from studio_sample import retry_unstarted
            return retry_unstarted(self, ref, sample)
        if movie.get('type') != 'file' or not movie.get('size'):
            return False
        if self.cancelled(ref) or self._json(self._path(key, 'receipt.json'),
                                             limit=CONTROL_BYTES, raw=True, missing=True) is not None:
            return False
        return self.notify('layers', key, revision, retry_from={None, revision}, replay=True)

    def repair(self, stage, key, revision, reason):
        """At most two distinct rejected versions per request, including after restarts."""
        if not self.event_branch:
            return
        root = {'editor':'editor', 'motion':'motion', 'layers':'queue'}[stage]
        record = dict(revision=revision, reason=reason)
        prior = {None}
        for index in (1, 2):
            path = f'/contents/{root}/{key}/repair-{index}.json'
            old = self._json(path, limit=CONTROL_BYTES, raw=True, missing=True)
            if old is None:
                if not self._call(path, CONTROL_BYTES, method='PUT', payload={
                        'message': 'Repair '+stage, 'content':base64.b64encode(canonical(record)).decode()}):
                    raise BridgeError('SIGNAL_CONFLICT')
                self.notify(stage,key,revision)
                return
            if old.get('revision') == revision:
                # The record may have persisted even when the signal PUT failed.
                if index == 1 and self._json(f'/contents/{root}/{key}/repair-2.json',
                                             limit=CONTROL_BYTES, raw=True, missing=True) is not None:
                    return
                if stage == 'layers':
                    # A second screen test may be needed while the rejected receipt still exists.
                    order = self.request(key)
                    if order and digest(order['binding']) == key and order['binding'].get('motion_version', 0) >= 5:
                        from studio_sample import pending
                        pending(self, dict(order['binding'], key=key, digest=digest(order)))
                self.notify(stage, key, revision, retry_from=prior)
                return
            prior.add(old.get('revision'))
        raise BridgeError('REPAIR_LIMIT')

    def request(self, key):
        return self._json(self._path(key, 'request.json'), limit=CONTROL_BYTES, raw=True, missing=True)

    def cancelled(self, ref):
        marker = cancellation(ref['job_id'], ref['draft_id'])
        recorded = self._json(cancellation_path(marker), limit=CONTROL_BYTES, raw=True, missing=True)
        if recorded is not None and recorded != marker:
            raise BridgeError('Некорректная запись отмены')
        return recorded is not None

    def cancel(self, marker):
        path = cancellation_path(marker)
        if not self.cancelled(marker):
            self._call(path, CONTROL_BYTES, method='PUT', payload={
                'message': 'Cancel art request', 'content': base64.b64encode(canonical(marker)).decode()})
        if not self.cancelled(marker):
            raise BridgeError('Отмена иллюстраций не подтверждена')

    def directed(self, binding, prepare):
        """Keep blocked plans outside queue/. No ImageGen consumer can see them as orders."""
        from motion_director import needs_review
        key = digest(binding)
        if self.cancelled(binding):
            raise BridgeError('Запрос иллюстраций отменён')
        if self.request(key) is not None:
            return self.publish(binding, prepare)
        path = '/contents/motion/' + key + '/plan.json'
        review = self._json(path, limit=CONTROL_BYTES, raw=True, missing=True)
        if review is None:
            beats = prepare()
            if not binding.get('smart') and not needs_review(beats):
                return self.publish(binding, lambda: beats)
            review = dict(binding=binding, beats=beats)
            body = canonical(review)
            if len(body) > CONTROL_BYTES:
                raise BridgeError('План движения слишком велик')
            self._call(path, CONTROL_BYTES, method='PUT', payload={
                'message': 'Smart motion ' + key if binding.get('smart') else 'Hold for motion direction', 'content': base64.b64encode(body).decode()})
            review = self._json(path, limit=CONTROL_BYTES, raw=True)
        if not isinstance(review, dict) or review.get('binding') != binding:
            raise BridgeError('План движения изменён')
        if binding.get('smart'):
            self.notify('motion',key)
        return {k: binding[k] for k in ('job_id','draft_id','voice_run_id')} | {
            'key': key, 'digest': digest(review), 'motion_review': True}

    def _direction(self, ref):
        key = ref['key']
        if not sha_ok(key):
            raise BridgeError('Неверный ключ плана')
        path = '/contents/motion/' + key
        answer = self._json(path+'/direction.json', limit=CONTROL_BYTES, raw=True, missing=True)
        if answer is None:
            return ref
        try:
            return self._accept_direction(ref, path, answer)
        except (BridgeError, ValueError, TypeError, KeyError) as error:
            bind_rejected_response(error, key, answer)
            raise

    def _accept_direction(self, ref, path, answer):
        from motion_director import apply_direction
        key = ref['key']
        review = self._json(path+'/plan.json', limit=CONTROL_BYTES, raw=True)
        if (not isinstance(answer, dict) or answer.get('approved') is not True
                or digest(review) != ref['digest'] or answer.get('plan_digest') != ref['digest']
                or digest(review['binding']) != key):
            raise BridgeError('Не подтверждена версия правок движения')
        routes = review['binding'].get('smart')
        if routes:
            from codex_smart import proof
            proof(answer, routes['motion'], 'Codex')
        edits = direction_edits(answer, routes)
        beats = apply_direction(review['beats'], edits, physical=bool(routes))
        return self.publish(dict(review['binding'], direction=digest(answer)), lambda: beats)

    @staticmethod
    def _check_motion(binding, request):
        if binding.get('motion_version') and 'parent_request' not in binding:
            from motion_director import needs_review
            if binding.get('smart') and not sha_ok(binding.get('direction')):
                raise BridgeError('Нет режиссуры Codex')
            if binding['motion_version'] == 6 and not all(b.get('director_version') == 6 for b in request['beats']):
                raise BridgeError('Неверная версия стандарта Shorts')
            if needs_review(request['beats'], physical=bool(binding.get('smart'))):
                raise BridgeError('План не прошёл контроль движения')

    def publish(self, binding, prepare):
        if self.cancelled(binding):
            raise BridgeError('Запрос иллюстраций отменён')
        key = digest(binding)
        request = self.request(key)
        if request is None:
            request = {'binding': binding, 'beats': prepare()}
            self._check_motion(binding, request)
            body = canonical(request)
            if len(body) > CONTROL_BYTES:
                raise BridgeError('Визуальный план слишком велик')
            self._call(self._path(key, 'request.json'), CONTROL_BYTES, method='PUT',
                       payload={'message': 'Smart layers ' + key if binding.get('smart') else 'Queue art request', 'content': base64.b64encode(body).decode()})
            request = self.request(key)  # Verify committed content following success or a conflict.
        if not isinstance(request, dict) or request.get('binding') != binding:
            raise BridgeError('Сохранённый запрос не совпадает с озвучкой')
        self._check_motion(binding, request)
        if binding.get('smart'):
            self.notify('layers',key)
        return {k: binding[k] for k in ('job_id', 'draft_id', 'voice_run_id')} | {
            'key': key, 'digest': digest(request),
            **({'motion_version': binding['motion_version']} if 'motion_version' in binding else {})}

    def bound_request(self, ref):
        request = self.request(ref['key'])
        if (not isinstance(request, dict) or digest(request) != ref['digest']
                or not isinstance(request.get('binding'),dict) or digest(request['binding']) != ref['key']
                or not all(request['binding'].get(k) == ref[k] for k in ('job_id','draft_id','voice_run_id'))):
            raise BridgeError('Запрос на иллюстрации изменился или отсутствует')
        return request

    def pending_short(self, ref, job):
        """Migrate an unrendered v1 static plan. Do not accept a late v1 receipt."""
        replan = job.get('art_replan_v6') is True and ref.get('motion_version') == 5
        if ref.get('motion_review') or (ref.get('motion_version') and not replan) or self.cancelled(ref):
            return self.status(ref)
        import common
        import motion_director
        import tts
        import worker
        from pathlib import Path
        from tempfile import TemporaryDirectory
        old = self.bound_request(ref)
        binding = old['binding']
        if (binding.get('orientation') != 'portrait' or 'parent_request' in binding
                or (not replan and not motion_director.needs_review(old['beats']))):
            return self.status(ref)
        if not pointer_ok(ref, job['id'], draft_id(job), job.get('voice_artifact_run_id')):
            raise BridgeError('Озвучка относится к другой редакции')
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            common.gh('run','download',str(ref['voice_run_id']),'-n','worker-output','-D',tmp,timeout=300)
            worker._verify_voice(root, job)
            if (file_digest(root/'narration.mp3') != binding['voice_sha256']
                    or file_digest(root/'audio_manifest.json') != binding['timing_sha256']):
                raise BridgeError('Изменились файлы озвучки')
            audio = tts.load_manifest(root/'audio_manifest.json')
        # Never dispatch a text model from the coordinator. Reuse the verified timing.
        def plan():
            if replan:
                from short_visual_standard import plan as still_plan
                return still_plan(job['draft']['scenes'], audio, dict(codex_smart=True))
            return motion_director.direct(job['draft']['scenes'], audio, {'_local_motion_only': True})

        new = dict(binding, motion_version=6 if replan else motion_director.VERSION, supersedes=ref['key'])
        if replan:
            new.pop('direction', None)
            new['epoch'] = 0
        marker = self._path(ref['key'], 'superseded.json')
        value = canonical(dict(request_digest=ref['digest'], replacement=digest(new)))
        saved = self._call(marker, CONTROL_BYTES, raw=True, missing=True)
        if saved is None:
            self._call(marker, CONTROL_BYTES, method='PUT', payload={
                'message':'Retire previous visual plan', 'content':base64.b64encode(value).decode()})
        elif saved != value:
            raise BridgeError('Конфликт версий плана движения')
        if self._call(marker, CONTROL_BYTES, raw=True) != value:
            raise BridgeError('Конфликт версий плана движения')
        return self.directed(new, plan), None

    def status(self, ref, epoch=0):
        if self.cancelled(ref):
            return ref, None
        if ref.get('motion_review'):
            return self._direction(ref), None
        if epoch:
            previous = self.bound_request(ref)
            beats = previous['beats']
            binding = dict(previous['binding'], epoch=epoch)
            if isinstance(epoch, dict):
                # The producer sees only the failed subset, numbered from zero as in v1.
                shots = epoch['shots']
                original = self.bound_request(previous['binding']['original']) if 'original' in previous['binding'] else previous
                beats = original['beats']
                if not shots or any(type(i) is not int or not 1 <= i <= len(beats) for i in shots):
                    raise BridgeError('План для исправления отсутствует')
                binding['original'] = previous['binding'].get('original', ref)
                binding['parent_request'] = ref
                beats = [beats[i-1] for i in shots]
            # Persist the child identity before interpreting any reply to it.
            return self.publish(binding, lambda: beats), None
        receipt = self._json(self._path(ref['key'], 'receipt.json'),
                             limit=CONTROL_BYTES, raw=True, missing=True)
        if receipt is None:
            if ref.get('motion_version',0) >= 5 and self.event_branch:
                from studio_sample import pending
                pending(self, ref)
            return ref, None
        try:
            return ref, self._accept_receipt(ref, receipt)
        except (BridgeError, ValueError, TypeError, KeyError) as error:
            bind_rejected_response(error, ref['key'], receipt)
            raise

    def _accept_receipt(self, ref, receipt):
        if (not isinstance(receipt, dict) or receipt.get('request_digest') != ref['digest']
                or receipt.get('approved') is not True or not sha_ok(receipt.get('commit'), COMMIT)
                or not sha_ok(receipt.get('catalog_sha256'))):
            raise BridgeError('Результат не подтверждён для текущего плана')
        if ref.get('motion_version',0) >= 4:
            binding = self.bound_request(ref)['binding']
            self._verify_visual_review(binding, receipt)
            if ref['motion_version'] >= 5:
                try:
                    original, rows, patches = self._catalog_chain(ref, receipt, binding['voice_sha256'],
                                                     binding['timing_sha256'], binding['orientation'])
                except DuplicateBaseError as error:
                    # Only a receipt bound to this exact request may be the parent of a repair.
                    if self.event_branch:
                        self.assert_receipt_current(ref, receipt)
                    error.repair_ref = ref
                    error.repair_receipt = {k: receipt[k] for k in ('commit','catalog_sha256',
                                            'request_digest','quality','layers') if k in receipt}
                    raise
                if self.event_branch:
                    self.verify_media(rows, binding['orientation'], original.get('motion_version'), patches)
                    self.assert_receipt_current(ref, receipt)
                else:
                    self._verify_catalog_files(rows)
        return {k: receipt[k] for k in ('commit','catalog_sha256','request_digest','quality','layers')
                     if k in receipt}

    def assert_catalog_current(self, ref, receipt):
        # A review can be committed after upload. Compare the last commit affecting
        # this directory, not the global HEAD, to allow unrelated commits.
        directory = self._path(ref['key'], 'catalog').removeprefix('/contents/')
        def version(sha=None):
            params = {'path': directory, 'per_page': 1}
            if sha is not None:
                params['sha'] = sha
            history = self._json('/commits?' + urlencode(params), limit=CONTROL_BYTES)
            if (not isinstance(history, list) or not history or not isinstance(history[0], dict)
                    or not sha_ok(history[0].get('sha'), COMMIT)):
                raise BridgeError('Art bridge временно недоступен')
            return history[0]['sha']
        if version(receipt['commit']) != version():
            raise BridgeError('CATALOG_REVISION_STALE')

    def assert_receipt_current(self, ref, receipt, *, normalized=False):
        self.assert_catalog_current(ref, receipt)
        current = self._json(self._path(ref['key'], 'receipt.json'),
                             limit=CONTROL_BYTES, raw=True, missing=True)
        if not isinstance(current, dict) or current.get('approved') is not True:
            raise BridgeError('CATALOG_REVISION_STALE')
        if (normalized and any(current.get(k) != v for k, v in receipt.items())
                or not normalized and digest(current) != digest(receipt)):
            raise BridgeError('CATALOG_REVISION_STALE')
        if self.cancelled(ref):
            raise BridgeError('Запрос иллюстраций отменён')

    @staticmethod
    def _verify_visual_review(binding, receipt):
        routes = binding.get('smart')
        if routes:
            from codex_smart import proof
            for role in ('layers', 'quality'):
                record = receipt.get(role)
                proof(record, routes[role], 'Codex')
                if (record.get('catalog_sha256') != receipt['catalog_sha256']
                        or record.get('request_digest') != receipt['request_digest']):
                    raise BridgeError('Проверка слоёв относится к другому каталогу')
            if binding.get('motion_version',0) >= 5:
                a, b = (receipt[role].get('review_id') for role in ('layers','quality'))
                if not a or not b or a == b:
                    raise BridgeError('INDEPENDENT_REVIEW_REQUIRED')
            checks = receipt['quality'].get('checks', {})
            if not all(checks.get(k) is True for k in ('geometry','captions','motion','consistency')):
                raise BridgeError('Не проведён визуальный контроль')

    def _catalog(self, ref, receipt, voice, timing, orientation):
        if self.cancelled(ref):
            raise BridgeError('Запрос иллюстраций отменён')
        request = self.bound_request(ref)
        bound = request['binding']
        self._verify_visual_review(bound, receipt)
        commit = receipt.get('commit')
        if (receipt.get('request_digest') != ref['digest'] or not sha_ok(commit, COMMIT)
                or bound.get('voice_sha256') != voice or bound.get('timing_sha256') != timing
                or bound.get('orientation') != orientation):
            raise BridgeError('Иллюстрации не совпадают со сценарием и озвучкой')
        path = self._path(ref['key'], 'catalog/')
        raw = self._call(path + 'manifest.json', CONTROL_BYTES, ref=commit, raw=True, missing=True)
        if raw is None:
            raise BridgeError('CATALOG_ASSET_MISSING')
        if sha256(raw).hexdigest() != receipt.get('catalog_sha256'):
            raise BridgeError('Хеш каталога не совпадает')
        try:
            manifest = json.loads(raw)
        except (UnicodeError, ValueError):
            raise BridgeError('CATALOG_SCHEMA_INVALID') from None
        ordered, files = validate_manifest(manifest, request, ref['digest'], check_duplicates=False)
        beats = request['beats']
        return bound, [(beat, clip, path, commit, files) for beat, clip in zip(beats, ordered)]

    def _verified_asset(self, path, commit, name, metadata):
        # A receipt is only evidence after the exact pinned bytes can be retrieved.
        size = metadata['bytes']
        if 'parts' in metadata:
            # Small independent transfers reconstruct the full original bytes without re-encoding.
            data = b''.join(self._verified_asset(path, commit, asset_part_name(name, i), part)
                            for i, part in enumerate(metadata['parts']))
        else:
            try:
                data = self._call(path + name, size, ref=commit, raw=True, missing=True)
            except BridgeError as error:
                if str(error) == 'Превышен допустимый размер art bridge':
                    raise BridgeError('CATALOG_ASSET_SIZE_MISMATCH') from None
                raise
            if data is None:
                raise BridgeError('CATALOG_ASSET_MISSING')
        if len(data) != size:
            raise BridgeError('CATALOG_ASSET_SIZE_MISMATCH')
        if sha256(data).hexdigest() != metadata['sha256']:
            raise BridgeError('CATALOG_ASSET_HASH_MISMATCH')
        return data

    def _verify_catalog_files(self, rows):
        # Verify the exact effective shot set, including previous revisions for
        # unreplaced shots, without rereading a shared file for each shot.
        seen = set()
        for beat, clip, path, commit, files in rows:
            layers = [clip] if beat['kind'] in ('hold','mechanism') else [clip, clip['motion']]
            for layer in layers:
                name = layer['file']
                if (path, commit, name) in seen:
                    continue
                seen.add((path, commit, name))
                self._verified_asset(path, commit, name, files[name])

    def _catalog_chain(self, ref, receipt, voice, timing, orientation):
        patches = []
        while True:
            bound, rows = self._catalog(ref, receipt, voice, timing, orientation)
            if 'parent_request' not in bound:
                break
            epoch = bound['epoch']
            patches.append((epoch['shots'], rows))
            ref, receipt = bound['parent_request'], epoch['receipt']
            if len(patches) > 8 or not pointer_ok(ref, bound['job_id'], bound['draft_id'], bound['voice_run_id']):
                raise BridgeError('Неверная цепочка исправлений иллюстраций')
        for shots, changes in reversed(patches):
            for number, row in zip(shots, changes, strict=True):
                if not 1 <= number <= len(rows) or rows[number-1][0] != row[0]:
                    raise BridgeError('Правка изменила тайминг или действие')
                rows[number-1] = row
        validate_unique_bases([row[0] for row in rows], [row[1] for row in rows],
                              changed=set(patches[0][0]) if patches else ())
        return bound, rows, bool(patches)

    def materialize(self, ref, receipt, root, voice, timing, orientation):
        bound, rows, patches = self._catalog_chain(ref, receipt, voice, timing, orientation)
        return self._write_catalog(rows, root, orientation, bound.get('motion_version'), patches)

    def _write_catalog(self, rows, root, orientation, motion_version, patches):
        ordered, beats, saved = [], [], set()
        total = 0
        for index, (beat, clip, path, commit, files) in enumerate(rows):
            clip['shot'] = index
            for layer in ([clip] if beat['kind'] in ('hold','mechanism') else [clip, clip['motion']]):
                filename, hashed = layer['file'], layer['sha256']
                # Different catalog revisions can legitimately reuse the same filename.
                suffix = '.mp4' if layer is clip else '.png'
                if not filename.endswith(suffix):
                    raise BridgeError('Некорректный тип слоя')
                local = hashed + suffix
                layer['file'] = local
                if local in saved:
                    continue
                size = files[filename]['bytes']
                total += size
                if total > MAX_TOTAL_BYTES:
                    raise BridgeError('Превышен допустимый размер каталога')
                data = self._verified_asset(path, commit, filename, files[filename])
                (root / local).write_bytes(data)
                saved.add(local)
            if patches:
                clip['id'] = 'shot-' + str(index)
            ordered.append(clip)
            if orientation == 'portrait' and motion_version == 2 and index == 0:
                beat = dict(beat, _legacy_motion=True)
            beats.append(beat)
        (root / 'clips.json').write_bytes(canonical({'version':1,'clips':ordered}))
        return beats, [clip['id'] for clip in ordered]

    def verify_media(self, rows, orientation, motion_version, patches):
        """Apply the consumer's MP4 and PNG checks to the full effective catalog."""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from subprocess import SubprocessError, TimeoutExpired
        from shutil import which
        from local_video import LocalVideoLibrary

        if not which('ffmpeg') or not which('ffprobe'):
            raise BridgeError('BRIDGE_VALIDATOR_UNAVAILABLE')
        with TemporaryDirectory(prefix='art-preflight-') as tmp:
            root = Path(tmp)
            beats, ids = self._write_catalog(rows, root, orientation, motion_version, patches)
            library = LocalVideoLibrary(root, root)
            by_id = {row['id']: row for row in library.clips}
            for shot, (beat, asset_id) in enumerate(zip(beats, ids, strict=True), 1):
                try:
                    clip = by_id[asset_id]
                    motion = library._motion(clip, beat)
                    if motion.get('file'):
                        Path(motion['file']).unlink()
                    library._stage(clip, required_duration=beat['duration']).unlink()
                except (ImportError, TimeoutExpired, FileNotFoundError):
                    raise BridgeError('BRIDGE_VALIDATOR_UNAVAILABLE') from None
                except (OSError, ValueError, TypeError, KeyError, SubprocessError):
                    raise BridgeError(f'CATALOG_MEDIA_INVALID: {shot}') from None


def validate_manifest(manifest, request, expected, *, check_duplicates=True):
    try:
        beats, orientation = request["beats"], request["binding"]["orientation"]
        clips, files = manifest['clips'], manifest['files']
        if (manifest.get('version') != 1 or manifest.get('request_digest') != expected
                or not isinstance(clips, list) or not isinstance(files, dict)
                or not isinstance(beats, list) or not 0 < len(clips) == len(beats) <= 640):
            raise ValueError
        ordered = sorted(clips, key=lambda row: row['shot'])
        ids, needed = [], {}
        from local_video import LocalVideoLibrary
        for i, (clip, beat) in enumerate(zip(ordered, beats)):
            if (type(clip.get('shot')) is not int or clip['shot'] != i or clip['orientation'] != orientation
                    or not LocalVideoLibrary._valid(clip) or clip.get('style') != 'brand_anime'):
                raise ValueError
            motion = clip['motion']
            if (motion.get('kind') != beat['kind'] or motion.get('subject') != beat['subject']
                    or motion.get('caption_zone') not in beat['caption_zones']):
                raise BridgeError('SHOT_MOTION_MISMATCH')
            if beat['kind'] not in ('hold','mechanism') and not str(motion.get('file')).endswith('.png'):
                raise BridgeError('LAYER_TYPE_INVALID')
            ids.append(clip['id'])
            for filename, hashed in [(clip['file'],clip['sha256'])] + (
                    [(motion['file'],motion['sha256'])] if beat['kind'] not in ('hold','mechanism') else []):
                if (not isinstance(filename,str) or not NAME.fullmatch(filename)
                        or not sha_ok(hashed) or filename in needed and needed[filename] != hashed):
                    raise ValueError
                needed[filename] = hashed
        if len(set(ids)) != len(ids) or set(files) != set(needed):
            raise ValueError
        total = 0
        for filename, hashed in needed.items():
            size = files[filename]['bytes']
            max_size = 4*1024**2 if filename.endswith('.png') else MAX_ASSET_BYTES
            if (type(size) is not int or not 0 < size <= max_size
                    or files[filename]['sha256'] != hashed):
                raise ValueError
            if 'parts' in files[filename]:
                parts = files[filename]['parts']
                count = (size + ASSET_PART_BYTES - 1) // ASSET_PART_BYTES
                if count < 2 or not isinstance(parts, list) or len(parts) != count:
                    raise ValueError
                for index, part in enumerate(parts):
                    expected_size = min(ASSET_PART_BYTES, size - index * ASSET_PART_BYTES)
                    if (not isinstance(part, dict) or set(part) != {'bytes', 'sha256'}
                            or type(part['bytes']) is not int or part['bytes'] != expected_size
                            or not sha_ok(part['sha256'])):
                        raise ValueError
            total += size
        if total > MAX_TOTAL_BYTES:
            raise ValueError
    except (ValueError, KeyError, AttributeError, TypeError):
        raise BridgeError('Каталог не покрывает утверждённые планы или нарушает ограничения') from None
    if check_duplicates:
        validate_unique_bases(beats, ordered)
    return ordered, files
