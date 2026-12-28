# Workers AI reservation checkpoint

This is an isolated interface and policy, with no provisioned backend. FLUX
remains disabled. Existing text production calls still use their previous
request counters. The worker usage snapshot and later Git merge cannot
serialize preflight decisions across runners.

## Conditions for a later rollout

Use a single private transactional authority for all requests from coordinator,
topic subprocess and worker. A possible store is one Cloudflare Durable Object
per account with transactional storage, subject to review of entitlement,
access and free-plan limits. No resource was provisioned. An alternative
private Git ref would need restricted writer access, immutable history, safe
initialization, and a trusted service enforcing expiry on commit. Updating
public repository files or relying on runner-local locks is unsuitable.

Provision one row per account and UTC day, with verified opening usage, only
after draining older requests and excluding untracked writers. Bind the ledger
to a canonical account identifier, an authenticated allowance source and a
server UTC clock. A missing or lost row must block dispatch until reconciled.
The store must check expiry inside the transaction, reject row deletion or
regression and atomically compare the whole old ledger, including attempt IDs.
Store only opaque bounded request IDs and counters, never prompts or credentials.

Before each HTTP attempt, persist a unique stable attempt ID and UTC day across
restarts. Reuse this ID for duplicate deliveries, including uncertain outcomes.
Pass Attempt.reserve_image as the FLUX callback. For text, call reserve_text
immediately before each provider POST in llm._try_model, including model switches,
repairs and retries. Require a verified, model-specific upper bound including
input, output, hidden reasoning and rounding. If that bound is unknown, skip
the provider. Disable transport-level automatic retries. Each intentional new
attempt needs its own reservation. No reservation can be refunded.

The admission ceiling is the minimum observed remaining allowance for the day
and 10,000. All reservations are subtracted even if a later snapshot may
already include them. This conservative rule can close admission early.
Keep 1,000 neurons untouched, allow at most 4,500 reserved image neurons and
charge 105 per attempt. The final five UTC minutes are a drain window.
Enforce a bounded send deadline at the authority and reconcile any in-flight
requests crossing midnight before opening the next row.

The SQLite fixture exercises contention and durable reopen on one Linux host.
Before deploying, repeat races and lost-ack tests across isolated runners
against the actual store with mocked provider traffic. Validate the allowance
source and text upper bounds independently. A local test cannot certify shared
account billing or host-to-host consistency.
