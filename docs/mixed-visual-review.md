# Mixed portrait visuals
An optional storyboard beat may request sequence typography for a short
spoken chain, or emphasis typography for a short phrase with a focus word or
number. Both use actual prepared word boundaries. The adapter accepts two to
four short tokens, fits text to the centre-safe width and rejects inserts
outside 1–2.75 seconds or a phrase already used as typography in the same
Short. Text appears in separate rows, with an upper vertical diagram for
sequence and a brief coral pulse for emphasis. Main captions remain on their
original word clock and stay below the graphic. Supported cutaway scenes keep
their existing route. Invalid type requests continue through regular asset
selection and fallback reporting.

Review with python tools/mixed_visual_fixture.py EXTRACTED_ARCHIVE NEW_OUTPUT
and src on PYTHONPATH. Use the existing authorized source archive
libfile_284ca5464a288191b63c490e0ad053f5. The fixture is a two-subject montage
with synthetic timing and silent input. It checks a local approved still, both
typography variants, and an original heating-mode cutaway. The fixture keeps
the real portrait convention of bottom captions on detailed cutaways.
