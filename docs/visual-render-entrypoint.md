# Shorts render integration checkpoint

On PR 49, worker.main restores the saved voice artifact and invokes
pipeline.render_draft. This passes the restored word timestamps to
build.build_video. Eligible non-mechanism storyboard scenes become
timed shots and search the existing stock source. Supported engineering
scenes can select a detailed cutaway within the render budget. Valid
short typography phrases append timed ASS events. A missing asset is
reported in asset_manifest.json. The approved local still mapping is an
optional builder input used by fixtures. The worker does not pass it.

Run the new routing test with

    PYTHONPATH=src python3 -B -m unittest discover -s tests -p test_worker_visual_route.py

The test exercises the real worker, prepared-audio restore, builder and
subtitles. Voice loading, media acquisition, encoding, decoding verification
and YouTube are fixtures. It proves three branches of the same routing
sequence and asset manifest, without creating media or estimating quality.

## Transfer to the Telegram review branch

PR 45 does not yet call this visual path. Its worker makes a review preview
and later accepts a separate private-upload decision. PR 49 calls YouTube
from pipeline.render_draft. Its builder also lacks PR 45's preview mix
helper, macOS caption filter and local scene cache. Copying either file
wholesale would regress the approved workflow. Preserve the PR 45 worker,
approval and upload code. Port the portrait shot selection and its visual
modules into that builder, preserve the voice-only base preview and shared
landscape behavior, then rerun the route through PR 45's preview boundary.
Keep budget and provider experiments outside this transfer.

For a 62–90 second visual check, start with an authorized existing voice
artifact for the same approved script. Check the actual word spans, then
assemble a matching set of authorized unique stills or stock footage and
supported cutaways. Review the asset manifest and any coverage gaps before
encoding a single offline Short. The six-second timing fixture in the
routing test is insufficient to validate full visual coverage, synchronization,
voice quality or image quality. The test never sends to YouTube.
