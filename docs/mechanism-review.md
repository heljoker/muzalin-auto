# Mechanism cutaways for vertical Shorts

Supported scene metadata is piston_compression and belt_drive. A scene must name
the expected parts and action in its narration. The piston visibly reduces the
chamber volume, and the belt visibly transfers motion between equal pulleys.
These are qualitative illustrations with no values inferred from the script.
Unsupported or unanchored mechanisms use the existing fallback. The stock path
uses existing Pixabay tags and excludes weak matches. Actual footage relevance
still requires visual review.

The normal renderer applies word-level caption emphasis without changing timing
or horizontal widths. Long is unaffected. No new service or install is required.

Run python -B -m unittest discover -s tests -p test_mechanism.py to verify the
two scenes in a four-second offline fixture, metadata validation, stock ranking and caption
times. That check does not cover a real script, real stock, or live Telegram.
Before rollout, review actual frames and narration from a complete isolated
Short, check the latest CI and diff against current main, and verify active job
protection before changing the single running poll.
