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
two four-second offline fixtures, metadata validation, stock ranking and caption
times. That check does not cover a real script, real stock, or live Telegram.
Before rollout, review actual frames and narration from a complete isolated
Short, check the latest CI and diff against current main, and verify active job
protection before changing the single running poll.

## Heat pump and optical fiber

The heating-mode heat pump cutaway keeps the outdoor coil, compressor, indoor coil
and expansion valve in fixed locations. The refrigerant moves through one closed
path. Outdoor and indoor air are separate. The optical fiber cutaway shows an
idealized guided ray in the core with a surrounding cladding and a receiving end.
Both are qualitative illustrations, independent of product model and dimensions.
An explicit scene intent and narration terms select these layouts. Inflected English
forms are accepted. Explanatory cutaways take precedence over general stock, while
realistic scenes keep the stock search. The checks are lexical and do not validate
the truth of narration or the pixels returned by a provider.

Sources for the review script and illustrations

- https://bsesc.energy.gov/sites/default/files/2023-09/Renewable%20Energy%20Systems%20-%20Chapter%2011.pdf#page=3
- https://betterbuildingssolutioncenter.energy.gov/sites/default/files/attachments/87812.pdf#page=94
- https://thefoa.org/tech/ref/basic/fiber.html

The isolated full-size sample uses offline Flite SLT after Edge rejected the TLS
certificate. The upload adapter is mocked. No authorized stock clip was found for
this sample. Mixed stock plus graphics, natural neural speech, and a live bot
deployment are outside this acceptance result.
