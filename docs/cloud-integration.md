# Cloud integration checkpoint

Base 9a8a611. Draft for review only. No merge, release, migration or live testing.
Includes the reviewed subsets in #34–44. Use this branch for combined tests.
The two independent changes to tests/test_core.py were combined locally.

## Reproduce in a disposable clone (Python 3.12, FFmpeg 7.1.6, DejaVu Sans Bold)

    python -m venv ../env
    ../env/bin/pip install -r requirements.txt
    ../env/bin/python -B -m unittest discover -s tests
    ../env/bin/python -B tools/offline_short.py
    ../env/bin/python -B tools/offline_long.py

The combined suite ran 124 tests successfully. Synthetic smoke renders call prepare_voice
and render_draft with a tone, generated timings, local fixtures and mocked YouTube upload.
They exercise media assembly, stream decoding and duration gates only.
They do not represent publishable narration or editorial acceptance.

| Fixture | MP4 | Wall seconds | Largest child RSS (KiB, Linux) | Working set on disk at finish (bytes) |
|---|---|---:|---:|---:|
| Short, seven fallback scenes | 63 s, 1080×1920, 30 fps, stereo 48 kHz | 78.98 | 1922276 | 48383428 |
| Long, six synthetic chapters with preview | 360 s, 1920×1080, 30 fps, stereo 48 kHz | 131.93 | 1961916 | 27753702 |

Long overlapped some unit testing. Do not compare these results as production benchmarks.
Plus quota, billing and human review duration are unknown.

## Open before deployment

- A1: verify Mac font selection, plugin Full and operator hook trust in a fresh session.
- B: verify delivery and restart with a disposable integration environment. Group chats need owner ID configuration.
  Scene-specific regeneration and scheduled dual-format planning remain open. No webhook migration.
- C: numeric matching only supports literal quantities. Require independent source, context and claim review.
- D: fingerprints cover one render. Persistent asset history, additional motion templates, selective caching
  and hardware comparison remain open.
- E: local remix only. Supply cleared tracks and verify the rights record manually. Wire mix choice,
  preview replacement and explicit claim checks before enabling music. Do not deploy the voice-only
  decision path for mixed videos.
- F: no external account or billing checks, live distributions, week-long acceptance or retention data.
  Confirm the account cannot incur charges. Never run a second poller.

Rollback by closing draft branches without merging. Do not restore or change production state.
