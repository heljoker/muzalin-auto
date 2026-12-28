# SQLite ledger and authenticated connectivity check

The review configuration is undeployed. Both workers.dev and preview URLs
are off. The only HTTP operation is a signed, bodyless POST to /v1/probe.
A 204 with a verified receipt proves access to the canonical object's
SQLite transaction. It grants no inference permission. Opening days and
reserving attempts remain internal. GitHub cannot submit balances, costs,
model names, prompts, account selectors or arbitrary RPC methods.

## Owner handoff

Once the owner has verified the intended Workers Free account, pair a **new
random 32-byte key** (64 lowercase hex characters from a password manager)
between that Worker's encrypted LEDGER_KEY secret and a protected GitHub
Actions environment secret of the same name. Enter it only in the secret
stores. Keep this key unique to this account, hostname and purpose.
Never supply an AI key or a Cloudflare deployment token to the runner.

## Provisioning checklist for an authorized operator

1. Verify the dashboard account ID against the intended Workers AI account,
   the Free plan, the existing workers.dev subdomain, and the availability
   of the script name. Stop on any mismatch or existing unrelated resource.
   Use an authenticated owner deployment session scoped to that account.
   Cloudflare lists Workers Scripts Write for script upload, secret and
   workers.dev operations. Wrangler may require account discovery permissions
   if the account is unspecified. No zone route, AI or GitHub deployment
   credential is required for the probe itself.
2. In a disposable copy with Wrangler 4, add top-level `account_id` to
   wrangler.toml before the binding tables. Set it to the verified account
   ID. Append the following table, replacing placeholders locally. Keep the
   config outside source control. Verify the two IDs match exactly and
   remove any conflicting deployment account override.

       [vars]
       LEDGER_ACCOUNT = "<same 32 lowercase hex account ID>"
       LEDGER_HOST = "internal-neuron-ledger.<verified-subdomain>.workers.dev"
       LEDGER_PROBE = "disabled"

3. Run `wrangler deploy --dry-run`, inspect the single SQLite migration and
   binding, then deploy privately with `wrangler deploy` only after verification.
   Pair the key as above, using the dashboard or the interactive prompt
   `wrangler secret put LEDGER_KEY` (this immediately deploys a version).
   To expose the probe set workers_dev to true and LEDGER_PROBE to "enabled"
   in that local config and deploy. Keep preview_urls false and logging of
   request headers disabled. The public endpoint consumes Worker requests
   even on invalid authentication. Disable it after the smoke check.
4. In a protected, owner-approved GitHub environment, restrict deployments
   to trusted code. Run Node 24.2+ `node tools/workers-ledger/runner.mjs`
   once from the reviewed commit with LEDGER_KEY scoped to that step,
   LEDGER_HOST as above, CLOUDFLARE_ACCOUNT_ID set to the same verified ID
   and LEDGER_PROBE=enabled. Use contents:read for checkout and disable
   credential persistence. Never supply secrets to PR jobs. Exit 0 confirms
   connectivity only. Exit 1, timeout or lost receipt means unconfirmed.
5. Set LEDGER_PROBE to "disabled" and workers_dev to false, redeploy and
   remove the paired key when retired. Preserve the namespace and its history.

The account ID and hostname are operator pins, not Cloudflare account
attestation. Each side authenticates the exact context with HMAC-SHA256.
The Worker checks the signature before invoking the fixed object. SQLite
consumes a random nonce once for the signed request lifetime (30 seconds,
up to 5 seconds future skew). The runner rejects redirects and requires a
separately signed receipt for its own nonce within 5 seconds. No retries.
Only the nonce and expiry enter the probe table. Expired rows are removed
on the next valid probe. Probe replay records are separate from permanent
reservation IDs. Future reservation transport requires a trusted, fresh
account-wide allowance and enforceable per-attempt costs before activation.

[Worker routing](https://developers.cloudflare.com/workers/configuration/routing/workers-dev/),
[secrets](https://developers.cloudflare.com/workers/configuration/secrets/),
[deployment account](https://developers.cloudflare.com/workers/wrangler/configuration/),
[script permissions](https://developers.cloudflare.com/api/workers/legacy/scripts/subdomain/methods/create/),
[Web Crypto](https://developers.cloudflare.com/workers/runtime-apis/web-crypto/).

## Local check

In a disposable copy of this directory on Linux with Node 24, run

    npm ci --ignore-scripts --no-audit --no-fund
    node --test ledger.test.mjs

Miniflare runs workerd with SQLite and a temporary persistent directory.
The test substitutes a deterministic UTC clock, simulates an aborted SQL
transaction, restarts the runtime and races requests across the same binding.
All allowance snapshots and costs are synthetic. The dedicated Workers ledger CI runs the same command with locked dependencies.

## Internal protocol

Use one protected namespace per account and a single object named
workers-ai-v1. Never expose its binding or accept arbitrary public RPC.
The authority takes a verified snapshot with a UTC epoch-day integer,
verifiedMs in Unix milliseconds, free set to true and integer remaining
allowance. A trusted reconciler must explicitly open each day after draining
earlier dispatches, setting drained and the verified openingImages spend.
Remaining already excludes opening usage. Missing rows deny reservations.
A newly empty namespace after storage loss must be quarantined until
reconciled. Restoring an older snapshot can invalidate replay protection.

Each reserve request carries the same UTC day and an opaque unique 64-character
lowercase hex attempt ID, stable across retries and days. Persist this ID
before dispatch and never derive it from sensitive content. Text requires a
verified positive integer upperBound covering the entire attempt. Images
require imageCap at most 4500 and always cost 105. Allowance evidence expires
after five minutes. Admission ends five minutes before midnight UTC. A lower
observed remaining balance can reduce the ceiling, even on denial. Subtracting
all reservations from that ceiling can stop admission early. Keep 1000 free.

A positive result permits a single immediate send subject to a fresh deadline
check. False, exceptions, delayed or lost responses all prohibit dispatch.
Never retry a potentially sent request or refund an attempt. The ledger
provides atomic admission only. Its guarantees depend on durable caller-side
attempt identity, all spending passing through the same authority, and a
trusted source for snapshots, text bounds and day opening. There is no
production transport or verified allowance feed in this experiment.

[Cloudflare SQLite storage](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/)
and [plan limits](https://developers.cloudflare.com/durable-objects/platform/pricing/).
