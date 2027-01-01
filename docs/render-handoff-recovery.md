# Render handoff recovery

The coordinator tracks submissions, verification and completion separately. Sending a notification does not confirm that an external processor received or started the job. If work is overdue, inspect the existing job before attempting another delivery. Handle duplicate delivery idempotently.

Verify the full media manifest and the pinned file revision before accepting results. Check media compatibility and repeated bases in the combined catalog. Preserve approved voice, timing and unchanged shots during repairs. A changed catalog needs a new acceptance decision.

Network retries are bounded. After the retry window, restore connectivity and recheck the existing job. Inspect status and progress before restarting any work. A cancelled operation stays cancelled.
