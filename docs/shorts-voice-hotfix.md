# Shorts voice timing and Telegram acknowledgement

Shorts accept a second hook from 25 through 35 seconds of actual narration.
The total length remains 62–90 seconds. Long keeps its midpoint rule.
A failed run without usable audio requires a fresh voice run for the same approved draft.
Telegram acknowledges a callback before writing the deduplication record.
The record is persisted before the callback action. Manual topic selection also acknowledges receipt.
The coordinator still handles slow work synchronously. Measure live latency after a controlled rollout.
