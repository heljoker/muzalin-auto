# Cloud integration checkpoint · PR 45

Base 9a8a611. Review branch only. No production deployment or live account checks.
Use this branch for combined testing, including the changes from #34–44.

## Reproduce in a disposable checkout

Use Python 3.12, FFmpeg with libass, libx264, AAC, blackdetect, freezedetect,
silencedetect, loudnorm and sidechaincompress, ffprobe and DejaVu Sans Bold.

    python -m venv ../env
    ../env/bin/pip install -r requirements.txt
    ../env/bin/python -B -m unittest discover -s tests
    ../env/bin/python -B tools/offline_short.py
    ../env/bin/python -B tools/offline_long.py

The existing check.yml push workflow runs discovery. The full-size scripts are separate.
They use synthetic tones, generated timestamps and local fixtures. They never start a poller.
Short returns a local file before upload. Long replaces the private upload endpoint with a mock.
These smoke tests do not establish editorial quality, human response times or throughput.

## Coordinator

- /scene 2 New narration changes one scene before approval. Long numbering follows flattened paragraphs.
  A new revision invalidates earlier buttons. /day and /week use UTC and count completed jobs.
  Configured Long days add a second shortlist after the Shorts slot if the queue clears within
  the catch-up window. No Long days were selected. A shortlist does not guarantee three videos.
- Duplicate Telegram update IDs and callback IDs are ignored. Stop keeps topic history.
  Restart cannot automatically retry an ambiguous upload. An uncertain outcome requires reconciliation.
- /topic and /longtopic accept subjects and exact links in configured feeds only.
  Keep a single poller. No webhook migration. Group use requires separate owner configuration.

## Evidence and visual review

The source checks flag unmatched numbers, repetition and prototype availability language.
Only set editorial_free_route_confirmed to true after validating account-level cost controls.
That enables a separate review request for news via pinned Cloudflare models. The code checks
line coverage and verbatim excerpts. It cannot establish the primary source, factual correctness,
or independence of the model provider. Evergreen topics remain manual. Never approve automatically.

For repeated local renders of one job in its own trusted directory, local_scene_cache: true
preserves silent segments, asset_manifest.json and scene_history.jsonl. Exact filters, frame count,
asset and output hashes govern reuse. GitHub Actions does not persist this cache. Search and final
encoding still repeat. Role-driven backgrounds support focus, signal, timeline, comparison and dialogue.
The QA gate reports 1.5 s black, 8 s silent or 15 s nearly static intervals. These thresholds need
editorial calibration. They do not prove intelligibility, synchronization or readability.

## Audio decision

The Short worker retains an audio-ready preview and the original narration as a temporary artifact.
The coordinator binds each edit to the current run and draft. Use /preview while the artifact is valid.
The existing two-day retention window remains a limit. A preview of 48 MB or larger is held.
Level and replacement use stream copy and fresh audio from narration. Long keeps its own configuration.

Only use a trusted local music/tracks.json array with file, sha256, title, author, source, rights,
attribution and a platforms object containing explicit true values for youtube, instagram and tiktok.
Supply the same cleared catalog on the rendering node. Never put restricted tracks in public Git.
No tracks are bundled. Catalog metadata is an operator assertion, not a license check.
With no eligible track select Без музыки, review the resulting preview and explicitly confirm rights
before a private upload. A changed hash or revoked catalog record blocks approval.
After private upload, inspect Studio manually and confirm no claims before a separate publication click.
Do not deploy without a controlled account test. No API automatically verifies claims.

## Open

Verify Mac, trusted plugin activation and interactive review. Confirm zero-cost accounts, approved music,
listening and device checks, expired artifacts and controlled cross-platform delivery. Measure actual quotas
and week-long acceptance separately. No live distribution or retention data. Roll back by closing the
unmerged branch. Do not alter production state.

## Verification log

Combined discovery passed 136 tests locally. The synthetic Short after the preview split ran in 89.30 s
(63 s, 1080×1920, 30 fps, stereo 48 kHz, 9,000,665 bytes). The original synthetic Long run completed in
131.93 s (360 s, 1920×1080, 30 fps, stereo 48 kHz). Machine times include synthetic content only.
Review the current check workflow for each commit separately. No Plus savings are inferred.

## Targeted acceptance after review

1. In a trusted, disposable development checkout record the exact PR commit. Run the
   legacy_guards, poll_controls, voice_binding, decisions and core test modules with
   unittest discovery. A stopped unknown dispatch must not adopt an unrelated run.
   A verified matching run must retain Stop through cancellation. Missing request IDs
   require manual reconciliation. Never infer absence from a timeout.
2. Leave unknown-format uploads private. For a legacy voice-only Short confirm the
   soundtrack and manually check rights and claims before a separate publication decision.
   Old unbound voice artifacts must be regenerated after a confirmed pre-upload failure.
3. On the actual Mac check the CLI, FFmpeg, ffprobe and font selection, then run the
   offline scripts above. Check both layouts, second hook and final question by eye.
   Check narration and the music mix on a phone and headphones.
4. Keep unapproved music outside the catalog. Confirm ownership, per-platform scope,
   attribution and hashes before adding a record. A catalog is not evidence of legal rights.
5. Only after separate authorization, use a separate test bot, private chat, test channel,
   isolated credentials, state directory and artifact storage. No production token, queue,
   second production poller or scheduled workflow. Disable public publishing at the adapter
   boundary. Exercise a single test update, duplicate delivery, cancellation, restart and
   private upload with synthetic media. Match the single private ID in Studio, inspect
   claims manually and choose Keep private. If isolation cannot be guaranteed, stay offline.
6. No merge or live cutover from these tests. Record results and known gaps before deployment.

## Integration checkpoint

Merged the verified Mac font and synthetic Long fixture changes with the current Shorts voice
hotfix and asynchronous topic selection. Shorts accept a second hook from 25 to 35 seconds
inclusive. Long retains its midpoint rule. Topic requests include the optional subject and
respect separate scheduled format slots. All requests share one coordinator.

A clean index after a failed push may still contain an unpushed snapshot commit. Persistence
checks the local tracking ref and retries that commit before allowing the pending operation.
The regression uses two disposable Git repositories and a real push failure. Git saves and
Actions dispatch still run synchronously. Live Telegram latency and the production migration
remain separate acceptance checks.
