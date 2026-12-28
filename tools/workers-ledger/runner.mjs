// One connectivity probe from an owner-controlled GitHub job. No AI permission.
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";

export async function probe(env, send = fetch) {
  try {
    const host = env.LEDGER_HOST;
    const account = env.CLOUDFLARE_ACCOUNT_ID;
    const secret = env.LEDGER_KEY;
    if (env.LEDGER_PROBE !== "enabled" ||
        !/^internal-neuron-ledger\.[a-z0-9-]{1,63}\.workers\.dev$/.test(host) ||
        !/^[a-f0-9]{32}$/.test(account) || /^0+$/.test(account) ||
        !/^[a-f0-9]{64}$/.test(secret) || /^0+$/.test(secret)) return false;
    const issued = Date.now();
    const nonce = randomBytes(32).toString("hex");
    const context = ["v1", account, host, "POST", "/v1/probe", issued, nonce].join("\n");
    const sign = label => createHmac("sha256", Buffer.from(secret, "hex"))
      .update(label + "\n" + context).digest();
    const signal = AbortSignal.timeout(5000);
    const response = await send("https://" + host + "/v1/probe", {
      method: "POST", redirect: "error", signal,
      headers: { Authorization: "LedgerV1 " + issued + "." + nonce + "." + sign("probe").toString("hex") },
    });
    const receipt = response.headers.get("X-Ledger-Receipt") || "";
    const elapsed = Date.now() - issued;
    return !signal.aborted && elapsed >= 0 && elapsed < 5000 && response.status === 204 &&
      /^[a-f0-9]{64}$/.test(receipt) && timingSafeEqual(sign("connected"), Buffer.from(receipt, "hex"));
  } catch {
    return false;
  }
}

if (import.meta.main) {
  const connected = await probe(process.env);
  console.log(connected ? "Ledger connectivity verified" : "Ledger connectivity unconfirmed");
  process.exitCode = connected ? 0 : 1;
}
