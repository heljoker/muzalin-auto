import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { Miniflare } from "miniflare";

const source = await readFile(new URL("./ledger.mjs", import.meta.url), "utf8");
const DAY = 86400000;
const noon = 20500 * DAY + DAY / 2;

// Test-only bridge in the local runtime. The deployed module has no fetch handler.
const bridge = `
export default {
  async fetch(request, env) {
    const [method, snapshot, attempt] = await request.json();
    const ledger = env.LEDGER.getByName("workers-ai-v1");
    const result = method === "open"
      ? await ledger.open(snapshot)
      : await ledger.reserve(snapshot, attempt);
    return Response.json(result);
  }
};`;

test("local workerd SQLite reservations across restarts", async t => {
  const directory = await mkdtemp(join(tmpdir(), "ledger-"));
  let runtime;
  t.after(async () => {
    await runtime?.dispose();
    await rm(directory, { recursive: true, force: true });
  });

  async function restart(now, failAfterInsert = false) {
    let module = source.replaceAll("Date.now()", String(now));
    if (failAfterInsert) {
      module = module.replace('sql.exec("UPDATE days SET charged=',
        'if (attempt.id) throw new Error("injected failure"); sql.exec("UPDATE days SET charged=');
    }
    await runtime?.dispose();
    runtime = new Miniflare({
      host: "127.0.0.1",
      durableObjectsPersist: directory,
      modules: true,
      script: module + bridge,
      compatibilityDate: "2025-09-01",
      durableObjects: { LEDGER: { className: "NeuronLedger", useSQLite: true } },
    });
    await runtime.ready;
  }

  async function invoke(method, snapshot, attempt) {
    const response = await runtime.dispatchFetch("http://localhost/", {
      method: "POST", body: JSON.stringify([method, snapshot, attempt]),
    });
    if (!response.ok) throw new Error((await response.text()).slice(0, 500));
    return response.json();
  }

  const snapshot = { day: 20500, free: true, verifiedMs: noon, remaining: 10000,
                     openingImages: 0, drained: true };
  const text = (n, upperBound) => ({
    kind: "text", id: n.toString(16).padStart(64, "0"), day: snapshot.day, upperBound,
  });
  const image = n => ({ ...text(n, 1), kind: "image", imageCap: 4500 });
  const reserve = (attempt, allowance = snapshot) => invoke("reserve", allowance, attempt);

  await restart(noon);
  assert.equal(await reserve(text(1, 1)), false);
  assert.equal(await invoke("open", { ...snapshot, drained: false }), false);
  assert.equal(await invoke("open", snapshot), true);
  assert.equal(await invoke("open", snapshot), false);
  for (const change of [{ free: false }, { remaining: null }, { verifiedMs: noon + 1 },
                        { verifiedMs: noon - 300000 }]) {
    assert.equal(await reserve(text(1, 1), { ...snapshot, ...change }), false);
  }
  assert.equal(await reserve(text(1, undefined)), false);
  await restart(noon, true);
  await assert.rejects(invoke("reserve", snapshot, text(1, 8790)));
  await restart(noon);
  // The deliberately aborted transaction left neither a charge nor an ID.
  assert.equal(await reserve(text(1, 8790)), true);
  // Simulate a lost acknowledgement, including replay as a different class.
  await reserve(image(2));
  await restart(noon + 1000);
  assert.equal(await reserve(text(2, 1)), false);
  const results = await Promise.all(Array.from({length: 12}, (_, i) =>
    reserve(i % 2 ? image(i + 3) : text(i + 3, 105))));
  assert.equal(results.filter(Boolean).length, 1);
  assert.equal(await reserve(text(20, 1)), false);

  const midnight = (snapshot.day + 1) * DAY;
  await restart(midnight - 300000);
  assert.equal(await invoke("open", { ...snapshot, verifiedMs: midnight - 300000 }), false);
  await restart(midnight + 1000);
  assert.equal(await reserve(image(21)), false);
  snapshot.day++;
  snapshot.verifiedMs = midnight + 1000;
  snapshot.remaining = 5600;
  snapshot.openingImages = 4395;
  assert.equal(await reserve(image(21)), false);
  assert.equal(await invoke("open", snapshot), true);
  assert.equal(await reserve(image(2)), false);
  const duplicates = await Promise.all(Array.from({length: 6}, () => reserve(image(21))));
  assert.equal(duplicates.filter(Boolean).length, 1);
  assert.equal(await reserve(image(22)), false);
  assert.equal(await reserve(text(23, 4496)), false);
  assert.equal(await reserve(text(24, 1), { ...snapshot, remaining: 1105 }), false);
  assert.equal(await reserve(text(25, 1)), false);
  const next = midnight + DAY;
  await restart(next);
  const opening = { ...snapshot, day: snapshot.day + 1, verifiedMs: next,
                    remaining: 10000, openingImages: 0 };
  assert.equal(await invoke("open", opening), true);
  await restart(next + DAY - 300000);
  const drain = { ...opening, verifiedMs: next + DAY - 300000 };
  assert.equal(await reserve({ ...text(31, 1), day: opening.day }, drain), false);
});
