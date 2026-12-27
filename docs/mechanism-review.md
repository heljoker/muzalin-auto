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

## Approved rich heating cutaway

The render geometry and 12-second camera path in rich_device.py come from the
approved project Library source libfile_fe04b5bcb338819180e0fae0aee93808.
Five unencoded frames were compared pixel-for-pixel against that source.
The same model can span adjacent supported heating scenes. The total authored
footage budget is 12 seconds per Short. This template only represents heating
mode, with a distinct outdoor unit, room, exchanger coils, compressor, inline
expansion restriction and separate air and refrigerant paths.

Other mechanism inserts are limited to 2.75 seconds. Longer scenes first seek
the specific subject in the existing stock path. When a clip cannot be obtained,
the existing abstract background remains and asset_manifest.json records the
seconds without a supported scene visual as visual_gap_seconds. Do not treat
these seconds as substantive imagery. The caption renderer is unchanged.

Review command: python -B tools/rich_preview.py NEW_DIRECTORY
It uses one scripted scene, no network and a silent final MP4.

Next IT storyboard for review: start on a physical fiber connector and matching
cable, then follow the same cable into a cutaway with jacket, cladding and core.
In the cutaway, trace a pulse through the core to a detector. Return to the
same connector. Use a real authorized close-up for the outer shape and identify
the optical cross-section as qualitative. This richer IT layout is a design
plan, separate from the existing short ray diagram.

## Projected-capacitive touchscreen cutaway

The second rich model shows the same phone from the outside and through its
glass and electrode layers. At the highlighted TX/RX crossing, the approaching
finger reduces the apparent mutual capacitance. The nearby controller detects
the change and the display marks the location. The field arcs and contrast are
qualitative, and the spacing is exaggerated for readability.
Model reference: Microchip, Mutual Capacitance
https://onlinedocs.microchip.com/oxy/GUID-7EC2A1B7-D9CD-4812-9F14-AE4A958E4C2F-en-US-8/GUID-2DE8250A-F32E-45BC-8AC7-0E5F4A752865.html

Review command: python -B tools/rich_preview.py NEW_DIRECTORY capacitive_touch
This uses build_video with one scripted scene and fixture timings, and strips
the fixture audio. The Linux run produced an 11-second 720x1280 MP4 that
decoded in full. Measured wall time was 13.07 seconds and total CPU time was
23.49 seconds. Peak RSS was 52 MiB for Python and 329 MiB for the largest
child. These are local fixture measurements. Both rich models share the
existing 12-second Shorts budget. The touch model applies to scenes that
explicitly describe the mutual-capacitance mechanism.
