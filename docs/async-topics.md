# Topic selection without blocking Telegram

The coordinator saves one request before launching a local subprocess.
The subprocess receives the selected format and a detached snapshot of
the duplicate registry. Telegram controls and state writes stay in the coordinator.
The coordinator checks the request ID and the current registry before saving a proposal.
Repeated requests reuse the pending request or show the existing proposal.
Stop and Restart cancel the pending request and discard late results.
A restarted coordinator can re-run an unfinished request with the same ID.
An interrupted network request may still consume provider quota.

While computation runs the Telegram wait is at most two seconds between
checks for a finished result. Telegram returns incoming commands as they arrive.
Git persistence, other synchronous actions and network outages can still add latency.
No second poller or workflow is required.

Run the isolated topic, core and hotfix ACK tests. Before deploying, measure
receipt latency and time to five verified topics independently using a test account.
