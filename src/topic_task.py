"""Isolated topic computation. No Telegram polling, state or publication writes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import send_topics


class TopicTask:
    def __init__(self, request, cfg, baseline):
        self.request = request
        self.baseline = baseline
        self.directory = tempfile.TemporaryDirectory(prefix='muzalin-topics-')
        self.path = Path(self.directory.name)
        try:
            (self.path / 'input.json').write_text(json.dumps(
                {'request': request, 'cfg': cfg, 'baseline': baseline}))
            self.process = subprocess.Popen(
                [sys.executable, '-B', __file__, self.directory.name],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            self.directory.cleanup()
            raise

    def result(self):
        return json.loads((self.path / 'result.json').read_text())

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.directory.cleanup()


def main(folder):
    payload = json.loads((folder / 'input.json').read_text())
    request = payload['request']
    baseline = payload['baseline']
    # Only the coordinator merges counters into the repository's usage file.
    os.environ['MUZALIN_STAGE'] = 'topic_selection'
    send_topics.llm.USAGE_FILE = folder / 'usage.json'
    send_topics.llm.USAGE_FILE.write_text(json.dumps(baseline))
    result = {'id': request['id'], 'topics': []}
    try:
        result['topics'] = send_topics.collect_topics(
            request['kind'], payload['cfg'], request['blocked'], request.get('query'))
        if not send_topics._topics_ok(result['topics']):
            result.update(topics=[], error='not_five')
    except RuntimeError as exc:
        reason = str(exc)
        if 'ответ обрезан лимитом' in reason:
            result['error'] = 'truncated'
        elif 'проверку структуры' in reason:
            result['error'] = 'not_five'
        else:
            result['error'] = 'ai_unavailable'
    except Exception:
        result['error'] = 'failed'
    (folder / 'result.json').write_text(json.dumps(result))


if __name__ == '__main__':
    main(Path(sys.argv[1]))
