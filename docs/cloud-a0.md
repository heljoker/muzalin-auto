# A0 · Cloud · 9a8a611
Linux x86_64, empty workspace before checkout. Mac and its local changes unknown.
Git 2.56.1, Python 3.12.16, Node 24.24.0, npm 11.21.3, Codex CLI 0.172.0-alpha.2.
Plugin management present, marketplace list empty. Ponytail Full 5.4.0, hook trust and live review unverified.
Cloud catalog lists Caveman, Verification Before Completion and Webapp Testing. Project skills exist in .agents.
Python metadata includes cryptography, PyYAML and Playwright. Missing requests, edge-tts, gTTS,
google-api-python-client, google-auth-oauthlib and google-auth-httplib2. Use isolated venv.
Remotion, OmniRoute and browser readiness unverified.

| Area | Finding and next check |
|---|---|
| pipeline.ensure_ffmpeg | FFmpeg/ffprobe 7.1.6, libx264, AAC, libass, subtitles, amix, loudnorm, sidechaincompress and DejaVu Sans Bold present. Missing fc-list can trigger sudo apt-get on macOS. Test both orientations offline. |
| poll.handle → _start_worker → _worker_finished | Single poll, draft → human edit/approval → voice → render. Restart can restore archived work. Test Stop, stale responses, uncertain dispatch and expired two-day artifacts. |
| yt.upload / poll._recover_upload_from_youtube / yt.publish | Keep private upload recovery separate from explicit publication. No live checks. |
| llm._ask_provider | Network and provider tokens. Exclude opaque openrouter/free. Confirm model, provider and free terms before generation. |
| build.build_video / subs.build_ass | Stock downloads use network, segments and narration use disk, encoding uses CPU. Existing animated fallback and coral captions need regression tests. Shared music configuration needs separate Shorts policy. |

Keep production unchanged. Review on isolated branches, discard unmerged changes to roll back.
No throughput or Plus quota measurements. No worker, poll or publication started.
