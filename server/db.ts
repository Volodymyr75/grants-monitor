import { createHash } from 'node:crypto';
import pg from 'pg';

export interface Queryable {
  query<T extends Record<string, unknown> = Record<string, unknown>>(
    sql: string, params?: unknown[]
  ): Promise<{ rows: T[] }>;
}

export interface Database extends Queryable {
  transaction<T>(work: (tx: Queryable) => Promise<T>): Promise<T>;
}

let pool: pg.Pool | undefined;
export function database(): Database {
  if (!process.env.DATABASE_URL) throw new Error('DATABASE_URL missing');
  pool ??= new pg.Pool({
    connectionString: process.env.DATABASE_URL,
    max: 2,
    connectionTimeoutMillis: 10000,
    idleTimeoutMillis: 5000,
    query_timeout: 15000,
  });
  const active = pool;
  return {
    query: (sql, params) => active.query(sql, params),
    async transaction(work) {
      const client = await active.connect();
      try {
        await client.query('BEGIN');
        const result = await work(client);
        await client.query('COMMIT');
        return result;
      } catch (error) {
        await client.query('ROLLBACK');
        throw error;
      } finally {
        client.release();
      }
    },
  };
}

export const hash = (value: string) => createHash('sha256').update(value).digest('hex');

// Textual dates preserve source precision, while actual timestamps are compared as timestamps.
export const futureDeadline = `(CASE WHEN d.precision = 'date' THEN d.value::date >= (now() AT TIME ZONE 'UTC')::date
  WHEN d.precision = 'datetime' THEN d.value::timestamptz >= now() ELSE false END)`;
export const statusSql = `CASE WHEN o.data->>'source_status' IN ('cancelled','closed') THEN o.data->>'source_status'
  WHEN CASE WHEN length(o.data->>'opens_at') = 10 THEN (o.data->>'opens_at')::date > (now() AT TIME ZONE 'UTC')::date
   ELSE (o.data->>'opens_at')::timestamptz > now() END THEN 'forthcoming'
  WHEN EXISTS (SELECT 1 FROM deadlines d WHERE d.opportunity_id=o.id)
   AND NOT EXISTS (SELECT 1 FROM deadlines d WHERE d.opportunity_id=o.id AND (d.value IS NULL OR ${futureDeadline})) THEN 'closed'
  ELSE o.data->>'source_status' END`;
