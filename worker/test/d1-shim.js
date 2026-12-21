// Tiny D1 look-alike on node:sqlite, for tests only. Applies every file in migrations/ to an in-memory database.
import { DatabaseSync } from "node:sqlite";
import { readdirSync, readFileSync } from "node:fs";

const dir = new URL("../migrations/", import.meta.url);

const returnsRows = (sql) => /^\s*(SELECT|WITH|PRAGMA)\b/i.test(sql) || /\bRETURNING\b/i.test(sql);

export function createD1() {
  const db = new DatabaseSync(":memory:");
  for (const f of readdirSync(dir).filter(f => f.endsWith(".sql")).sort()) db.exec(readFileSync(new URL(f, dir), "utf8"));

  function exec(sql, args) {
    const st = db.prepare(sql);
    if (returnsRows(sql)) {
      const results = st.all(...args).map(r => ({ ...r }));
      return { results, success: true, meta: { changes: 0, last_row_id: 0, rows_read: results.length } };
    }
    const r = st.run(...args);
    return { results: [], success: true, meta: { changes: Number(r.changes), last_row_id: Number(r.lastInsertRowid) } };
  }

  function prepare(sql) {
    const make = (args) => ({
      sql, args,
      bind: (...a) => make(a),
      first: async () => (exec(sql, args).results[0] ?? null),
      all: async () => exec(sql, args),
      run: async () => exec(sql, args),
    });
    return make([]);
  }

  async function batch(stmts) {
    db.exec("BEGIN");
    try {
      const out = stmts.map(s => exec(s.sql, s.args));
      db.exec("COMMIT");
      return out;
    } catch (e) { db.exec("ROLLBACK"); throw e; }
  }

  return { prepare, batch, raw: db };
}
