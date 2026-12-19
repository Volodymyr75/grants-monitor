import { readdir, readFile } from 'node:fs/promises';
import pg from 'pg';

const connectionString=process.env.DATABASE_URL_UNPOOLED||process.env.DATABASE_URL;
if(!connectionString)throw new Error('Set DATABASE_URL_UNPOOLED or DATABASE_URL in the server environment.');
const client=new pg.Client({connectionString,connectionTimeoutMillis:10000});
try{
  await client.connect();
  await client.query('BEGIN');
  await client.query('SELECT pg_advisory_xact_lock(58347291)');
  await client.query('CREATE TABLE IF NOT EXISTS schema_migrations(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())');
  const dir=new URL('../migrations/neon/',import.meta.url);
  for(const name of (await readdir(dir)).filter(n=>n.endsWith('.sql')).sort()){
    if((await client.query('SELECT 1 FROM schema_migrations WHERE name=$1',[name])).rowCount)continue;
    await client.query(await readFile(new URL(name,dir),'utf8'));
    await client.query('INSERT INTO schema_migrations(name) VALUES($1)',[name]);
    console.log('Applied '+name);
  }
  await client.query('COMMIT');
  console.log('Database schema is up to date.');
}catch(error){
  await client.query('ROLLBACK').catch(()=>{});
  console.error('Migration failed. Check database connectivity and schema.');
  process.exitCode=1;
}finally{await client.end().catch(()=>{});}
