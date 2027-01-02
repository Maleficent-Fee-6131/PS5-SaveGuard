// Shared in-memory D1-compatible wrapper around Node's built-in SQLite for tests.
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";

export function openTestDb() {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync(new URL("./schema.sql", import.meta.url), "utf8"));
  const DB = {
    raw: db,
    prepare(sql) {
      const stmt = db.prepare(sql);
      return {
        sql,
        params: {},
        bind(...values) {
          this.params = Object.fromEntries(values.map((value, i) => ["?" + (i + 1), value]));
          return this;
        },
        execute() {
          return { results: stmt.all(this.params || {}) };
        },
      };
    },
    batch(statements) {
      db.exec("BEGIN IMMEDIATE");
      try {
        const results = statements.map((s) => s.execute());
        db.exec("COMMIT");
        return results;
      } catch (error) {
        db.exec("ROLLBACK");
        throw error;
      }
    },
  };
  return { db, DB };
}
