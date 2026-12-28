## B — Telegram controls (partial)

Base 9a8a611. Scope limited to poll.py and offline tests.

- Match chat and sender on both messages and callbacks. In private chats the sender defaults to the chat ID. Groups fail closed unless TELEGRAM_OWNER_ID is explicitly configured. The current poll workflow does not pass this variable. Confirm private-chat use or wire the owner separately before deploying to a group. Commands require exact names.
- Persist pending cancellation before contacting Actions. Keep the worker until completion. Restart only resumes live work and never automatically extracts legacy archives.
- Require the current script revision on approval and editing buttons. Reissue older buttons with /script. Only the latest edit fragment button can finish editing. /done remains available. The character count includes line breaks.

Run `python3 -B tests/test_poll_controls.py -v` from the repository root. Seven passed with Python 3.12 on Linux using mocked services through handle. Initial baseline had six failures in seven tests before extending the edit test with a stale button check. No real Telegram or worker, state, uploads or credentials used. Mac, plugin review, service integration, complete queue and weekly acceptance remain unverified.

Rollback before deployment by closing this PR. No migration. If reverting deployed code, reissue script buttons and review any pending cancellation before resuming.

Integration check on isolated base sources with this branch's poll.py and tests, Python 3.12:

- `../env/bin/python -B -m unittest discover -s tests -p 'test_core.py'` — 82 passed after updating three obsolete expectations (sender, latest edit button and no archive replay).
- `../env/bin/python -B -m unittest discover -s tests -p 'test_poll_controls.py'` — 7 passed.
