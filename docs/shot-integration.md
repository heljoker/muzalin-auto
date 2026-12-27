# Portrait shot beats

The portrait pipeline passes its prepared word clock to the builder. An optional
storyboard uses half-open word indices and exact spoken phrases. Supported
mechanism scenes keep their existing insert path. Caption preparation retains
original scene indices and its original word clock. Stock uses existing provider
filters; the builder additionally rejects identical downloaded bytes or a reused
canonical provider ID within the same portrait. This does not detect re-encoded
near duplicates or prove relevance from provider metadata.

The optional still mapping is trusted caller input for authorized local images.
It is not read from LLM output. Missing or rejected media retains the fallback
background and records uncovered seconds. The manifest records shot durations,
queries, source identity, content hash and fallback status. There is no live
image generator in this change.

The detached Linux fixture uses the five original images and phrases from
Library libfile_284ca5464a288191b63c490e0ad053f5. Extract that authorized archive
and run python tools/shot_fixture.py EXTRACTED_ROOT NEW_OUTPUT, with src on
PYTHONPATH. The fixture has a synthetic phrase clock and silent audio input.
It exercises the normal builder, caption rendering and FFmpeg decoder.
