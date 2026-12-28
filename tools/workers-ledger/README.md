# Internal reservation ledger experiment

This directory is an undeployed SQLite Durable Object prototype. The module
exports only the Durable Object. It has no public fetch handler. The local
test constructs a separate loopback bridge in memory. No account setup,
API tokens, provider calls, or changes to the Python dispatch path are needed.

## Local check

In a disposable copy of this directory on Linux with Node 24, run

    npm install --no-save --ignore-scripts --no-audit --no-fund miniflare@4.20260730.0
    node --test ledger.test.mjs

Miniflare runs workerd with SQLite and a temporary persistent directory.
The test substitutes a deterministic UTC clock, simulates an aborted SQL
transaction, restarts the runtime and races requests across the same binding.
All allowance snapshots and costs are synthetic. CI for the surrounding
Python application is a separate check.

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
