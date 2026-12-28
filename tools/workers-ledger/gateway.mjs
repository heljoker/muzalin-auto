export { NeuronLedger } from "./ledger.mjs";

const encoder = new TextEncoder();
const hex = bytes => Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, "0")).join("");
const decode = value => Uint8Array.from(value.match(/../g), pair => parseInt(pair, 16));

function deny() {
  return new Response(null, { status: 403, headers: { "Cache-Control": "no-store" } });
}

export default {
  async fetch(request, env) {
    try {
      const { LEDGER_KEY: secret, LEDGER_ACCOUNT: account, LEDGER_HOST: host } = env;
      if (env.LEDGER_PROBE !== "enabled" || typeof secret !== "string" ||
          !/^[0-9a-f]{64}$/.test(secret) || /^0+$/.test(secret) ||
          !/^[0-9a-f]{32}$/.test(account) || /^0+$/.test(account) ||
          !/^internal-neuron-ledger\.[a-z0-9-]{1,63}\.workers\.dev$/.test(host) ||
          request.method !== "POST" || request.url !== "https://" + host + "/v1/probe" ||
          (request.body !== null && request.headers.get("Content-Length") !== "0")) return deny();

      const match = /^LedgerV1 ([0-9]{13})\.([a-f0-9]{64})\.([a-f0-9]{64})$/.exec(
        request.headers.get("Authorization") || "");
      if (!match) return deny();
      const [, issued, nonce, mac] = match;
      const age = Date.now() - Number(issued);
      if (age < -5000 || age >= 30000) return deny();
      const key = await crypto.subtle.importKey("raw", decode(secret),
        { name: "HMAC", hash: "SHA-256" }, false, ["verify", "sign"]);
      const context = ["v1", account, host, "POST", "/v1/probe", issued, nonce].join("\n");
      if (!await crypto.subtle.verify("HMAC", key, decode(mac), encoder.encode("probe\n" + context))) {
        return deny();
      }

      const ledger = env.LEDGER.getByName("workers-ai-v1");
      if (await ledger.probe(nonce, Number(issued)) !== true) return deny();
      const receipt = await crypto.subtle.sign("HMAC", key, encoder.encode("connected\n" + context));
      return new Response(null, { status: 204, headers: {
        "Cache-Control": "no-store", "X-Ledger-Receipt": hex(receipt),
      } });
    } catch {
      return deny();
    }
  },
};
