import { timingSafeEqual } from 'node:crypto';
import { InputError, statuses, kinds } from '../shared/model.ts';
import { compileSearch } from '../shared/search.ts';
import { hash, statusSql, futureDeadline, type Database, type Queryable } from './db.ts';
import { json,id,first,runById,startRun,ingest,finishRun } from './ingest.ts';

type Env = {DB:Database; INGEST_TOKEN?:string; STALE_HOURS?:string};

async function body(request:Request) {
  if(!request.headers.get('content-type')?.includes('application/json'))throw new InputError('Потрібен application/json.');
  const reader=request.body?.getReader();if(!reader)throw new InputError('Порожній запит.');
  const chunks:Uint8Array[]=[];let size=0;
  while(true){
    const {value,done}=await reader.read();if(done)break;
    size+=value.length;if(size>350000){await reader.cancel();throw new InputError('Пакет перевищує 350 KB.');}chunks.push(value);
  }
  try{
    const parsed=JSON.parse(Buffer.concat(chunks).toString('utf8'));
    if(!parsed||typeof parsed!=='object'||Array.isArray(parsed))throw new Error();return parsed;
  }catch{throw new InputError('Некоректний JSON.');}
}

function authorized(request:Request,token?:string) {
  if(!token||token.length<32)return false;
  return timingSafeEqual(Buffer.from(hash(request.headers.get('Authorization')??''),'hex'),Buffer.from(hash('Bearer '+token),'hex'));
}

async function list(db:Queryable,p:URLSearchParams) {
  const search=compileSearch(p.get('q')??'',p.get('expand')!=='0');
  const args:unknown[]=[...search.values];
  const bind=(v:unknown)=>{args.push(v);return '$'+args.length;};
  const clauses:string[]=[];
  if(search.sql)clauses.push(`o.search_vector @@ (${search.sql})`);
  for(const [key,column,allowed] of [['kind',"o.data->>'kind'",kinds],['status',`(${statusSql})`,statuses]] as const){
    const value=p.get(key);if(!value)continue;
    if(!(allowed as readonly string[]).includes(value))throw new InputError('Некоректний фільтр '+key);
    clauses.push(`${column}=${bind(value)}`);
  }
  const source=p.get('source');
  if(source){
    if(!await first(db,'SELECT 1 FROM sources WHERE id=$1',[id(source)]))throw new InputError('Некоректний фільтр source');
    clauses.push(`o.source_id=${bind(source)}`);
  }
  const researchField=p.get('research_field');
  if(researchField){
    if(!/^\d{1,20}$/.test(researchField))throw new InputError('Некоректна галузь досліджень.');
    clauses.push(`(o.data->'research_fields') @> ${bind(JSON.stringify([{id:researchField}]))}::jsonb`);
  }
  for(const key of ['added_after','deadline_before','deadline_after']){
    const value=p.get(key);
    if(value&&(!/^\d{4}-\d{2}-\d{2}$/.test(value)||!Number.isFinite(Date.parse(value))||new Date(value).toISOString().slice(0,10)!==value))throw new InputError('Формат дати: YYYY-MM-DD.');
  }
  if(p.get('added_after'))clauses.push(`o.first_seen_at>=(${bind(p.get('added_after'))}::date::timestamp AT TIME ZONE 'UTC')`);
  if(p.get('deadline_after')||p.get('deadline_before')){
    const bounds=['d.opportunity_id=o.id'];
    if(p.get('deadline_after'))bounds.push(`left(d.value,10)>=${bind(p.get('deadline_after'))}`);
    if(p.get('deadline_before'))bounds.push(`left(d.value,10)<=${bind(p.get('deadline_before'))}`);
    clauses.push('EXISTS(SELECT 1 FROM deadlines d WHERE '+bounds.join(' AND ')+')');
  }
  if(p.get('changed')==='1')clauses.push('EXISTS(SELECT 1 FROM changes c WHERE c.opportunity_id=o.id)');
  const page=Number(p.get('page')??1);
  if(!Number.isSafeInteger(page)||page<1||page>500)throw new InputError('Некоректна сторінка.');
  const sort=p.get('sort')??'relevance';if(!['relevance','newest','deadline'].includes(sort))throw new InputError('Некоректне сортування.');
  const where=clauses.length?' WHERE '+clauses.join(' AND '):'';
  const rank=search.sql?`ts_rank_cd(o.search_vector, (${search.sql}))`:'0';
  const order=sort==='deadline'?'next_deadline ASC NULLS LAST':sort==='relevance'&&search.sql?'rank DESC,o.first_seen_at DESC':'o.first_seen_at DESC';
  const total=await first(db,'SELECT count(*)::int AS total FROM opportunities o'+where,args.slice());
  const rows=await db.query(`SELECT o.id,o.source_id,o.first_seen_at,o.last_verified_at,o.updated_at,o.initial_import,
    o.data->>'title' AS title,o.data->>'summary' AS summary,o.data->>'kind' AS kind,o.data->>'source_status' AS source_status,
    o.data->>'programme' AS programme,o.data->>'organizer' AS organizer,${statusSql} AS status,${rank} AS rank,
    o.data->>'description_scope' AS description_scope,
    (SELECT d.value FROM deadlines d WHERE d.opportunity_id=o.id AND ${futureDeadline}
      ORDER BY CASE WHEN d.precision='date' THEN d.value::date::timestamp AT TIME ZONE 'UTC' ELSE d.value::timestamptz END LIMIT 1) AS next_deadline,
    EXISTS(SELECT 1 FROM changes c WHERE c.opportunity_id=o.id) AS has_changes
    FROM opportunities o${where} ORDER BY ${order},o.id LIMIT 20 OFFSET ${bind((page-1)*20)}`,args);
  return json({items:rows.rows,total:total?.total??0,page,page_size:20,expansions:search.expansions});
}

export async function handle(request:Request,env:Env):Promise<Response> {
  const url=new URL(request.url),db=env.DB;
  const path=url.pathname==='/api/index'||url.pathname==='/api/index.ts'
    ? '/'+(url.searchParams.get('__route')??'') : url.pathname.replace(/^\/api(?=\/)/,'');
  if(request.headers.get('origin')&&request.headers.get('origin')!==url.origin)return json({error:'Дозволено лише той самий домен.'},403);
  try{
    if(request.method==='POST'){
      if(!authorized(request,env.INGEST_TOKEN))return json({error:'Потрібна авторизація.'},401);
      const b=await body(request);
      if(path==='/runs/start')return await startRun(db,b);
      if(path==='/ingest')return await ingest(db,b);
      if(path==='/runs/finish')return await finishRun(db,b);
      return json({error:'Маршрут не знайдено.'},404);
    }
    if(request.method!=='GET')return json({error:'Метод не підтримується.'},405);
    if(path==='/status'){
      const sources=(await db.query('SELECT * FROM sources ORDER BY id')).rows;
      const runs=(await db.query(`SELECT r.*,CASE WHEN r.state='running' AND (l.expires_at IS NULL OR l.expires_at<=now()) THEN 'expired' ELSE r.state END AS effective_state
        FROM sync_runs r LEFT JOIN leases l ON l.run_id=r.run_id ORDER BY started_at DESC LIMIT 40`)).rows;
      const hours=Number(env.STALE_HOURS??30);
      return json({checked_at:new Date().toISOString(),stale_hours:hours,sources:sources.map(s=>({...s,stale:!s.last_success_at||Date.now()-Date.parse(String(s.last_success_at))>hours*3600000})),runs});
    }
    if(path==='/runs/records'){
      if(!authorized(request,env.INGEST_TOKEN))return json({error:'Потрібна авторизація.'},401);
      const source=id(url.searchParams.get('source_id')),offset=Number(url.searchParams.get('offset')??0);
      if(!Number.isSafeInteger(offset)||offset<0)throw new InputError('Некоректний offset.');
      const result=await db.query(`SELECT s.external_id,o.data->>'primary_url' AS primary_url,o.data->>'title' AS title,o.data->>'opens_at' AS opens_at,o.data->>'published_at' AS published_at FROM source_records s JOIN opportunities o ON o.id=s.opportunity_id
        WHERE s.source_id=$1 AND (${statusSql}) NOT IN ('closed','cancelled') ORDER BY o.last_verified_at,o.id LIMIT 100 OFFSET $2`,[source,offset]);
      return json({results:result.rows});
    }
    if(path.startsWith('/runs/')){
      const run=await runById(db,id(decodeURIComponent(path.slice(6))));return run?json({run}):json({error:'Запуск не знайдено.'},404);
    }
    if(path.startsWith('/opportunities/')){
      const opp=await first(db,`SELECT o.id,o.source_id,o.data,o.first_seen_at,o.last_seen_at,o.last_verified_at,o.updated_at,o.initial_import,${statusSql} AS status FROM opportunities o WHERE id=$1`,[id(path.slice('/opportunities/'.length))]);
      if(!opp)return json({error:'Запис не знайдено.'},404);
      const history=(await db.query('SELECT id::text,opportunity_id,source_id,field,old_value,new_value,changed_at FROM changes WHERE opportunity_id=$1 ORDER BY changed_at DESC,changes.id DESC LIMIT 200',[opp.id])).rows;
      const changes=history.map(c=>({...c,old_value:c.old_value===null?null:JSON.stringify(c.old_value),new_value:c.new_value===null?null:JSON.stringify(c.new_value)}));
      const {data,...metadata}=opp;
      return json({opportunity:{...metadata,...(data as Record<string,unknown>)},changes});
    }
    if(path==='/opportunities')return await list(db,url.searchParams);
    return json({error:'Маршрут не знайдено.'},404);
  }catch(error){
    if(error instanceof InputError)return json({error:error.message},400);
    return json({error:'Сервіс тимчасово недоступний. Перевірте квоти та стан бази.'},503);
  }
}
