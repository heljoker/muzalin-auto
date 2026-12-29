import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class JournalTest(unittest.TestCase):
    def test_project_hooks(self):
        root = Path(__file__).resolve().parents[2]
        hooks = json.loads((root / ".codex/hooks.json").read_text())["hooks"]
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home)
            for event in ("PreToolUse", "PostToolUse", "PostModelRequest"):
                data = dict(hook_event_name=event, tool_name="Bash", turn_id="PRIVATE",
                            tool_use_id="PRIVATE", tool_input={"command": "PRIVATE"},
                            tool_response={"exit_code": 1, "stdout": "PRIVATE"},
                            error="PRIVATE", status="failed", token_usage={"total_tokens": 15})
                subprocess.run(hooks[event][0]["hooks"][0]["command"], shell=True, check=True,
                               input=json.dumps(data), text=True, cwd=root, env=env)
            log = Path(home) / ".local/state/muzalin-auto/tools.jsonl"
            self.assertNotIn("PRIVATE", log.read_text())
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(log.read_text().splitlines()), 3)
            result = subprocess.check_output(["python3", ".codex/hooks/journal.py", "report"],
                                             cwd=root, env=env, text=True)
            self.assertRegex(result, r"Bash error [0-9]+ms")
            self.assertIn("total_tokens 15 coverage 1/1", result)
            self.assertIn("'failed': 1", result)


if __name__ == "__main__":
    unittest.main()
