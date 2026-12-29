"""Private, content-addressed handoff between the voice worker and ImageGen."""
import base64
from hashlib import file_digest as hash_file, sha256
import json
import os
import re
from time import monotonic

import requests

CONTROL_BYTES = 512 * 1024
MAX_ASSET_BYTES = 32 * 1024**2
MAX_TOTAL_BYTES = 256 * 1024**2
SHA = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')
NAME = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9._-]{0,120}\.(?:mp4|png)')


class BridgeError(RuntimeError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')


def digest(value):
    return sha256(canonical(value)).hexdigest()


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
                    if len(body) + len(chunk) > limit or monotonic() > deadline:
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

    def publish(self, binding, prepare):
        if self.cancelled(binding):
            raise BridgeError('Запрос иллюстраций отменён')
        key = digest(binding)
        request = self.request(key)
        if request is None:
            request = {'binding': binding, 'beats': prepare()}
            body = canonical(request)
            if len(body) > CONTROL_BYTES:
                raise BridgeError('Визуальный план слишком велик')
            self._call(self._path(key, 'request.json'), CONTROL_BYTES, method='PUT',
                       payload={'message': 'Queue art request', 'content': base64.b64encode(body).decode()})
            request = self.request(key)  # Verify committed content following success or a conflict.
        if not isinstance(request, dict) or request.get('binding') != binding:
            raise BridgeError('Сохранённый запрос не совпадает с озвучкой')
        return {k: binding[k] for k in ('job_id', 'draft_id', 'voice_run_id')} | {
            'key': key, 'digest': digest(request)}

    def bound_request(self, ref):
        request = self.request(ref['key'])
        if (not isinstance(request, dict) or digest(request) != ref['digest']
                or not isinstance(request.get('binding'),dict) or digest(request['binding']) != ref['key']
                or not all(request['binding'].get(k) == ref[k] for k in ('job_id','draft_id','voice_run_id'))):
            raise BridgeError('Запрос на иллюстрации изменился или отсутствует')
        return request

    def status(self, ref, epoch=0):
        if self.cancelled(ref):
            return ref, None
        if epoch:
            previous = self.bound_request(ref)
            binding = dict(previous['binding'], epoch=epoch)
            ref = self.publish(binding, lambda: previous['beats'])
        receipt = self._json(self._path(ref['key'], 'receipt.json'),
                             limit=CONTROL_BYTES, raw=True, missing=True)
        if receipt is None:
            return ref, None
        if (not isinstance(receipt, dict) or receipt.get('request_digest') != ref['digest']
                or receipt.get('approved') is not True or not sha_ok(receipt.get('commit'), COMMIT)
                or not sha_ok(receipt.get('catalog_sha256'))):
            raise BridgeError('Результат не подтверждён для текущего плана')
        return ref, {k: receipt[k] for k in ('commit','catalog_sha256','request_digest')}

    def materialize(self, ref, receipt, root, voice, timing, orientation):
        if self.cancelled(ref):
            raise BridgeError('Запрос иллюстраций отменён')
        request = self.bound_request(ref)
        bound = request['binding']
        commit = receipt.get('commit')
        if (receipt.get('request_digest') != ref['digest'] or not sha_ok(commit, COMMIT)
                or bound.get('voice_sha256') != voice or bound.get('timing_sha256') != timing
                or bound.get('orientation') != orientation):
            raise BridgeError('Иллюстрации не совпадают со сценарием и озвучкой')
        path = self._path(ref['key'], 'catalog/')
        raw = self._call(path + 'manifest.json', CONTROL_BYTES, ref=commit, raw=True)
        if sha256(raw).hexdigest() != receipt.get('catalog_sha256'):
            raise BridgeError('Хеш каталога не совпадает')
        try:
            manifest = json.loads(raw)
            clips, files, beats = manifest['clips'], manifest['files'], request['beats']
            if (manifest.get('version') != 1 or manifest.get('request_digest') != ref['digest']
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
                    raise ValueError
                ids.append(clip['id'])
                for filename, hashed in [(clip['file'],clip['sha256'])] + (
                        [(motion['file'],motion['sha256'])] if beat['kind'] != 'hold' else []):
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
                total += size
            if total > MAX_TOTAL_BYTES:
                raise ValueError
        except (ValueError, KeyError, AttributeError, TypeError):
            raise BridgeError('Каталог не покрывает утверждённые планы или нарушает ограничения') from None
        for filename, hashed in needed.items():
            size = files[filename]['bytes']
            data = self._call(path + filename, size, ref=commit, raw=True)
            if len(data) != size or sha256(data).hexdigest() != hashed:
                raise BridgeError('Файл иллюстрации не совпадает с каталогом')
            (root / filename).write_bytes(data)
        (root / 'clips.json').write_bytes(canonical({'version':1,'clips':ordered}))
        return beats, ids
