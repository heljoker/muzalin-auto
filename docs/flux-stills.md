# FLUX.2 klein-4b stills, disabled checkpoint

The portrait pipeline has no caller for this adapter. The default is disabled.
Only text-to-image is supported. This keeps reservation at 105 neurons per
720 × 1280 request, rounded up from the documented 104.2-neuron one-megapixel
minimum. The image subbudget must be explicit and may not exceed 4,500 neurons
per UTC day. It is part of the same Workers AI allowance as text models. Failed
and uncertain calls retain their reservation. No automatic retries.

Before a later isolated activation, verify in Cloudflare that the intended
account has Workers Free, that requests stop at the free allowance without paid
overage, and that today's Workers AI usage leaves enough shared quota. Verify
that the inference token is restricted to this account with Workers AI Read
(the run API accepts this permission). Store it only in the approved secret
store. The adapter requires an independently verified snapshot no more than
five minutes old and a durable atomic reservation service covering image and
other AI usage. That service and a trusted source for the allowance snapshot
must be integrated before activation. If account-wide consumption cannot be
bounded, leave the adapter disabled.

Model contract:
https://developers.cloudflare.com/workers-ai/models/flux-2-klein-4b/
https://developers.cloudflare.com/changelog/post/2026-01-15-flux-2-klein-4b-workers-ai/
https://developers.cloudflare.com/workers-ai/platform/pricing/
https://developers.cloudflare.com/api/ai/methods/run-model/index.md
