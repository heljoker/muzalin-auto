import { DurableObject } from "cloudflare:workers";

// One private namespace per Workers AI account. The caller never chooses the account.
const NAME = "workers-ai-v1";
const DAY = 86400000;
const WINDOW = 300000;
const FREE = 10000;
const MARGIN = 1000;
const IMAGE = 105;
const IMAGE_LIMIT = 4500;

function integer(value, min, max) {
  return Number.isSafeInteger(value) && value >= min && value <= max;
}

function valid(snapshot, now, day) {
  return snapshot?.free === true && snapshot.day === day &&
    integer(snapshot.remaining, 0, FREE) &&
    integer(snapshot.verifiedMs, Math.max(day * DAY, now - WINDOW + 1), now) &&
    now < (day + 1) * DAY - WINDOW;
}

export class NeuronLedger extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    if (!ctx.id.equals(env.LEDGER.idFromName(NAME))) {
      throw new Error("Wrong ledger binding");
    }
    this.storage = ctx.storage;
    const sql = ctx.storage.sql;
    sql.exec("CREATE TABLE IF NOT EXISTS days (day INTEGER PRIMARY KEY, ceiling INTEGER NOT NULL, charged INTEGER NOT NULL, images INTEGER NOT NULL)");
    sql.exec("CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY, day INTEGER NOT NULL)");
  }

  // Connectivity only. Separate replay records never open or charge an AI day.
  probe(nonce, issued) {
    return this.storage.transactionSync(() => {
      const now = Date.now();
      if (typeof nonce !== "string" || !/^[a-f0-9]{64}$/.test(nonce) ||
          !integer(issued, now - 29999, now + 5000)) return false;
      const sql = this.storage.sql;
      sql.exec("CREATE TABLE IF NOT EXISTS probes (nonce TEXT PRIMARY KEY, expires INTEGER NOT NULL)");
      sql.exec("CREATE INDEX IF NOT EXISTS probe_expiry ON probes(expires)");
      sql.exec("DELETE FROM probes WHERE expires <= ?", now);
      const inserted = sql.exec("INSERT OR IGNORE INTO probes VALUES (?, ?) RETURNING nonce",
        nonce, issued + 30000);
      return inserted.toArray().length === 1;
    });
  }

  // Internal trusted reconciliation only. No automatic opening on a reserve call.
  open(snapshot) {
    return this.storage.transactionSync(() => {
      const now = Date.now();
      const day = Math.floor(now / DAY);
      if (!valid(snapshot, now, day) || snapshot.drained !== true ||
          !integer(snapshot.openingImages, 0, Math.min(IMAGE_LIMIT, FREE - snapshot.remaining))) {
        return false;
      }
      const sql = this.storage.sql;
      const { latest } = sql.exec("SELECT MAX(day) AS latest FROM days").one();
      if (latest !== null && latest >= day) return false;
      sql.exec("INSERT INTO days VALUES (?, ?, 0, ?)", day, snapshot.remaining, snapshot.openingImages);
      return true;
    });
  }

  reserve(snapshot, attempt) {
    return this.storage.transactionSync(() => {
      const now = Date.now();
      const day = Math.floor(now / DAY);
      if (!valid(snapshot, now, day) || attempt?.day !== day ||
          typeof attempt.id !== "string" || !/^[a-f0-9]{64}$/.test(attempt.id)) return false;

      const image = attempt.kind === "image";
      if (!image && attempt.kind !== "text") return false;
      if (image && !integer(attempt.imageCap, IMAGE, IMAGE_LIMIT)) return false;
      const amount = image ? IMAGE : attempt.upperBound;
      if (!integer(amount, 1, FREE - MARGIN)) return false;

      const sql = this.storage.sql;
      const [row] = sql.exec("SELECT * FROM days ORDER BY day DESC LIMIT 1").toArray();
      if (row?.day !== day) return false;
      // A lower verified allowance also constrains subsequent smaller attempts.
      const ceiling = Math.min(row.ceiling, snapshot.remaining);
      if (ceiling < row.ceiling) {
        sql.exec("UPDATE days SET ceiling=? WHERE day=?", ceiling, day);
      }
      const total = row.charged + amount;
      const images = row.images + (image ? IMAGE : 0);
      if (total + MARGIN > ceiling || (image && images > attempt.imageCap)) return false;
      if (sql.exec("SELECT 1 FROM attempts WHERE id=?", attempt.id).toArray().length) return false;
      sql.exec("INSERT INTO attempts VALUES (?, ?)", attempt.id, day);
      sql.exec("UPDATE days SET charged=?, images=? WHERE day=?", total, images, day);
      return true;
    });
  }
}
