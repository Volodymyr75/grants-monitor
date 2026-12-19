import { InputError, required, validateOpportunity } from '../shared/model.ts';
import { hash, type Database, type Queryable } from './db.ts';

export const json = (data: unknown, status = 200) => Response.json(data, { status, headers: { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' } });
export const id = (v: unknown) => {
  const s = required(v,160);
  if (!/^[a-zA-Z0-9_.:-]+$/.test(s)) throw new InputError('Некоректний ідентифікатор.');
  return s;
};
export async function first<T extends Record<string,unknown> = Record<string,unknown>>(db: Queryable, sql: string, params: unknown[] = []) {
  return (await db.query<T>(sql,params)).rows[0];
}
type Run = Record<string, unknown> & {run_id:string;source_id:string;state:string;initial_import:boolean;cursor:string|null};
export const runById = (db:Queryable,run:string) => first<Run>(db,'SELECT * FROM sync_runs WHERE run_id=$1',[run]);
const conflict=(message:string)=>json({error:message},409);

// Every write transaction locks the source first. Independent sources may run concurrently.
async function lockSource(db:Queryable,source:string) {
  const row=await first(db,'SELECT * FROM sources WHERE id=$1 FOR UPDATE',[source]);
  if(!row)throw new InputError('Невідоме джерело.');
  return row;
}

export async function startRun(db:Database,b:any) {
  const run=id(b.run_id),source=id(b.source_id);
  return db.transaction(async tx=>{
    const s=await lockSource(tx,source);
    const old=await runById(tx,run);
    if(old){
      if(old.source_id!==source)throw new InputError('run_id уже належить іншому джерелу.');
      return json({run:old,replayed:true});
    }
    const lease=await first(tx,'SELECT *,expires_at>now() AS active FROM leases WHERE source_id=$1',[source]);
    if(lease?.active)return conflict('Джерело вже обробляється.');
    if(lease){
      await tx.query("UPDATE sync_runs SET state='expired',finished_at=now(),error='lease_expired' WHERE run_id=$1 AND state='running'",[lease.run_id]);
      await tx.query('DELETE FROM leases WHERE source_id=$1',[source]);
    }
    const inserted=await first<Run>(tx,`INSERT INTO sync_runs(run_id,source_id,started_at,state,initial_import,cursor)
      VALUES($1,$2,now(),'running',$3,$4) ON CONFLICT(run_id) DO NOTHING RETURNING *`,[run,source,!s.bootstrap_complete,s.cursor]);
    if(!inserted)throw new InputError('run_id уже зайнятий.');
    await tx.query("INSERT INTO leases(source_id,run_id,expires_at) VALUES($1,$2,now()+interval '25 minutes')",[source,run]);
    return json({run:inserted});
  });
}

export async function ingest(db:Database,b:any) {
  const run=id(b.run_id),source=id(b.source_id),batch=id(b.batch_id);
  if(!Array.isArray(b.records)||!b.records.length||b.records.length>5)throw new InputError('Пакет: від 1 до 5 записів.');
  const records: {external_id:string;data:ReturnType<typeof validateOpportunity>;raw:string}[] = b.records.map((x:any)=>{
    if(!x||typeof x!=='object')throw new InputError('Некоректний запис.');
    return {external_id:required(x.external_id,300),data:validateOpportunity(x.data),raw:required(x.raw,70000)};
  });
  if(new Set(records.map(x=>x.external_id)).size!==records.length)throw new InputError('Дублікат ID у пакеті.');
  const payloadHash=hash(JSON.stringify({run,source,records}));
  return db.transaction(async tx=>{
    await lockSource(tx,source);
    const existing=await first(tx,'SELECT payload_hash FROM ingest_batches WHERE batch_id=$1',[batch]);
    if(existing)return existing.payload_hash===payloadHash?json({accepted:records.length,replayed:true}):conflict('Ключ пакета повторено з іншим вмістом.');
    const sync=await first<Run>(tx,`SELECT r.* FROM sync_runs r JOIN leases l ON l.source_id=r.source_id AND l.run_id=r.run_id
      WHERE r.run_id=$1 AND r.source_id=$2 AND r.state='running' AND l.expires_at>now()`,[run,source]);
    if(!sync)return conflict('Оренда запуску неактивна.');
    const receipt=await first(tx,`INSERT INTO ingest_batches(batch_id,run_id,source_id,payload_hash,created_at)
      VALUES($1,$2,$3,$4,now()) ON CONFLICT(batch_id) DO NOTHING RETURNING batch_id`,[batch,run,source,payloadHash]);
    if(!receipt){
      const stored=await first(tx,'SELECT payload_hash FROM ingest_batches WHERE batch_id=$1',[batch]);
      return stored?.payload_hash===payloadHash?json({accepted:records.length,replayed:true}):conflict('Ключ пакета повторено з іншим вмістом.');
    }
    for(const record of records){
      const data=JSON.stringify(record.data), opportunity=hash(source+':'+record.external_id);
      await tx.query(`INSERT INTO opportunities(id,source_id,data,first_seen_at,last_seen_at,last_verified_at,updated_at,initial_import)
        VALUES($1,$2,$3::jsonb,now(),now(),now(),now(),$4)
        ON CONFLICT(id) DO UPDATE SET data=excluded.data,last_seen_at=now(),last_verified_at=now(),
        updated_at=CASE WHEN opportunities.data IS DISTINCT FROM excluded.data THEN now() ELSE opportunities.updated_at END`,[opportunity,source,data,sync.initial_import]);
      await tx.query(`INSERT INTO source_records(source_id,external_id,opportunity_id,raw,normalized_hash,fetched_at)
        VALUES($1,$2,$3,$4,$5,now()) ON CONFLICT(source_id,external_id) DO UPDATE SET
        raw=excluded.raw,normalized_hash=excluded.normalized_hash,fetched_at=now()`,[source,record.external_id,opportunity,record.raw,hash(data)]);
    }
    await tx.query('UPDATE sync_runs SET records=records+$1 WHERE run_id=$2',[records.length,run]);
    await tx.query("UPDATE leases SET expires_at=now()+interval '25 minutes' WHERE source_id=$1 AND run_id=$2",[source,run]);
    return json({accepted:records.length});
  });
}

export async function finishRun(db:Database,b:any) {
  const run=id(b.run_id);
  if(!['success','partial','failed'].includes(b.state))throw new InputError('Некоректний стан запуску.');
  const error=b.error===null?null:id(b.error),cursor=b.cursor==null?null:required(b.cursor,2000);
  const coverage=validateCoverage(b.coverage,b.state);
  return db.transaction(async tx=>{
    const initial=await runById(tx,run);
    if(!initial)return json({error:'Запуск не знайдено.'},404);
    await lockSource(tx,initial.source_id);
    const current=(await runById(tx,run))!;
    if(current.state!=='running')return json({run:current,replayed:true});
    if(!await first(tx,'SELECT 1 FROM leases WHERE run_id=$1 AND expires_at>now()',[run]))return conflict('Оренда минула.');
    await tx.query('UPDATE sync_runs SET state=$1,finished_at=now(),error=$2,cursor=$3,coverage=$4::jsonb WHERE run_id=$5',[b.state,error,cursor,coverage===null?null:JSON.stringify(coverage),run]);
    await tx.query(`UPDATE sources SET last_success_at=CASE WHEN $1='success' THEN now() ELSE last_success_at END,
      cursor=$2,bootstrap_complete=bootstrap_complete OR coalesce($1='success' AND $2=coalesce(config->>'bootstrap_cursor', CASE WHEN adapter='sedia' THEN '1' ELSE '0' END),false)
      WHERE id=$3`,[b.state,cursor,current.source_id]);
    await tx.query('DELETE FROM leases WHERE run_id=$1',[run]);
    await tx.query("DELETE FROM ingest_batches WHERE created_at<now()-interval '30 days'");
    await tx.query("DELETE FROM sync_runs WHERE started_at<now()-interval '90 days' AND run_id NOT IN (SELECT run_id FROM ingest_batches) AND state<>'running'");
    return json({run:await runById(tx,run)});
  });
}

function validateCoverage(value:unknown,state:string) {
  if(value===undefined||value===null)return null;
  if(typeof value!=='object'||Array.isArray(value))throw new InputError('Некоректні показники охоплення.');
  const x=value as Record<string,unknown>,scope=x.coverage_scope;
  if(typeof scope!=='string'||!['catalog','first_page','feed_window','filtered','batch'].includes(scope)||typeof x.capped!=='boolean'||typeof x.complete!=='boolean')throw new InputError('Некоректні показники охоплення.');
  const count=(key:string):number|null=>{
    const n=x[key];
    if(n===null)return null;
    if(typeof n!=='number'||!Number.isSafeInteger(n)||n<0||n>1000000000)throw new InputError('Некоректний лічильник охоплення.');
    return n;
  };
  const reported_total=count('reported_total'),scanned_unique=count('scanned_unique'),matched_postdoc=count('matched_postdoc'),details_verified=count('details_verified');
  if(matched_postdoc!==null&&scanned_unique!==null&&matched_postdoc>scanned_unique)throw new InputError('Некоректна кількість postdoc.');
  if(x.complete&&(state!=='success'||scope!=='catalog'||x.capped||reported_total===null||scanned_unique===null||scanned_unique<reported_total))throw new InputError('Повний обхід не підтверджено.');
  return {coverage_scope:scope,reported_total,scanned_unique,matched_postdoc,details_verified,capped:x.capped,complete:x.complete};
}
