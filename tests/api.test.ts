import {test,type TestContext} from 'node:test';
import assert from 'node:assert/strict';
import {PGlite} from '@electric-sql/pglite';
import {readFileSync,readdirSync} from 'node:fs';
import {handle} from '../server/api.ts';
import {compileSearch} from '../shared/search.ts';
import {computedStatus,type Opportunity} from '../shared/model.ts';
import type {Database} from '../server/db.ts';
const token='test-only-token-with-more-than-32-characters';
async function setup(t:TestContext,limit=Infinity){
 const sql=new PGlite();await sql.waitReady;t.after(()=>sql.close());
 const migrations=new URL('../migrations/neon/',import.meta.url);
 for(const name of readdirSync(migrations).filter(name=>name.endsWith('.sql')).sort().slice(0,limit))await sql.exec(readFileSync(new URL(name,migrations),'utf8'));
 const db:Database={query:(query,params)=>sql.query(query,params),transaction:(work)=>sql.transaction(tx=>work(tx))};
 const env={DB:db,INGEST_TOKEN:token};
 return {sql,db,async call(path:string,payload?:unknown,auth=true){const response=await handle(new Request('https://catalog.test/api'+path,{method:payload?'POST':'GET',headers:{'Content-Type':'application/json',...(auth?{Authorization:'Bearer '+token}:{})},body:payload?JSON.stringify(payload):undefined}),env);return {status:response.status,data:await response.json() as any};}};
}
const sample=():Opportunity=>({title:'Scientific machine learning 2027',description:'Turbulence and fluid dynamics research',summary:'Research funding',kind:'grant',organizer:'University',programme:'Horizon Europe',topics:['fluid dynamics'],source_status:'open',published_at:null,opens_at:null,primary_url:'https://example.org/call',funding:{amount_min:null,amount_max:null,total_budget:null,currency:null,original:null},eligibility:{text:'Universities',applicant_type:null,geography:null,evidence_url:'https://example.org/call'},deadlines:[{stage:'1',value:'2027-01-01',timezone:null,precision:'date',original:'1 January 2027'}]});
async function start(call:Awaited<ReturnType<typeof setup>>['call'],run='run1',source='eu-funding'){assert.equal((await call('/runs/start',{run_id:run,source_id:source})).status,200);}
function payload(data=sample(),batch='b1',external='topic-2027',run='run1'){return {run_id:run,source_id:'eu-funding',batch_id:batch,records:[{external_id:external,data,raw:JSON.stringify(data)}]};}

test('search grammar: phrases, implicit AND, OR, binary NOT, Ukrainian expansion and syntax errors',()=>{
 assert.match(compileSearch('fluid turbulence').sql,/&&/);assert.match(compileSearch('"fluid dynamics" OR mathematics NOT clinical').sql,/!!/);
 assert.ok(compileSearch('машинне навчання').values.includes('machine learning'));assert.deepEqual(compileSearch('машинне навчання',false).expansions,[]);
 for(const input of ['NOT x','x AND','(x','x)','"unclosed','x OR OR y'])assert.throws(()=>compileSearch(input));
 assert.ok(compileSearch('title:foo * -x').values.includes('title:foo'));
});
test('authorization, payload limits, source validation, lease exclusion',async(t)=>{
 const {call}=await setup(t);assert.equal((await call('/ingest',payload(),false)).status,401);
 assert.equal((await call('/runs/start',{run_id:'a',source_id:'bogus'})).status,400);
 await start(call);assert.equal((await call('/runs/start',{run_id:'other',source_id:'eu-funding'})).status,409);
 assert.equal((await call('/ingest',{...payload(),records:Array(6).fill(payload().records[0])})).status,400);
 assert.equal((await call('/ingest',{...payload(),records:[{...payload().records[0],raw:'x'.repeat(360000)}]})).status,400);
});
test('idempotent import, field history, exact IDs across years, FTS update and filters',async(t)=>{
 const {db,call}=await setup(t);await start(call);
 assert.equal((await call('/ingest',payload())).status,200);
 assert.equal((await call('/ingest',payload())).data.replayed,true);
 assert.equal((await call('/ingest',payload(sample(),'b2'))).status,200);
 assert.equal((await db.query('SELECT count(*)::int AS n FROM opportunities')).rows[0].n,1);
 assert.equal((await db.query('SELECT count(*)::int AS n FROM changes')).rows[0].n,0);
 let data=sample();data.deadlines[0].value='2027-02-01';data.title='Aerodynamics fellowship';
 assert.equal((await call('/ingest',payload(data,'b1'))).status,409);
 assert.equal((await call('/ingest',payload(data,'b3'))).status,200);
 const row=(await db.query('SELECT * FROM opportunities')).rows[0];
 const detail=(await call('/opportunities/'+row.id)).data;
 assert.ok(detail.changes.some((c:any)=>c.field==='deadlines'));assert.equal(detail.opportunity.deadlines[0].value,'2027-02-01');
 assert.equal((await call('/opportunities?q=Aerodynamics')).data.total,1);
 assert.equal((await call('/opportunities?q=Scientific')).data.total,0);
 assert.equal((await call('/opportunities?q=turbulence%20AND%20fluid&kind=grant&source=eu-funding&deadline_after=2027-01-31&deadline_before=2027-02-02')).data.total,1);
 assert.equal((await call('/opportunities?q=fluid%20NOT%20turbulence')).data.total,0);
 assert.equal((await call('/opportunities?q=%22fluid%20dynamics%22')).data.total,1);
 assert.equal((await call('/opportunities?kind=postdoc')).data.total,0);
 assert.equal((await call('/opportunities?q=x%20AND')).status,400);
 assert.equal((await call('/opportunities?page=NaN')).status,400);
 assert.equal((await call('/ingest',payload(sample(),'b4','topic-2028'))).status,200);
 assert.equal((await db.query('SELECT count(*)::int AS n FROM opportunities')).rows[0].n,2);
 assert.equal((await db.query("SELECT count(*)::int AS n FROM opportunities WHERE search_vector @@ to_tsquery('simple', 'aerodynamics')")).rows[0].n,1);
});
test('unknown dates, multistage deadlines and per-stage date filter',async(t)=>{
 const {call}=await setup(t);await start(call);const data=sample();data.deadlines=[{stage:'early',value:'2000-01-01',timezone:null,precision:'date',original:null},{stage:'late',value:'2099-01-01',timezone:null,precision:'date',original:null}];
 assert.equal(computedStatus(data),'open');await call('/ingest',payload(data));
 assert.equal((await call('/opportunities?status=open')).data.total,1);
 assert.equal((await call('/opportunities?deadline_after=2027-01-01&deadline_before=2028-01-01')).data.total,0);
 data.deadlines[1]={stage:'late',value:null,timezone:null,precision:'unknown',original:'To be announced'};
 assert.equal(computedStatus(data),'open');await call('/ingest',payload(data,'b2'));
 assert.equal((await call('/opportunities?status=open')).data.total,1);
});
test('failed source does not close entries or block another source; finish replay and stale monitoring',async(t)=>{
 const {call}=await setup(t);await start(call);await call('/ingest',payload());
 const finish={run_id:'run1',state:'failed',error:'http_503',cursor:'2'};assert.equal((await call('/runs/finish',finish)).status,200);
 assert.equal((await call('/runs/finish',finish)).data.replayed,true);
 assert.equal((await call('/opportunities?status=open')).data.total,1);await start(call,'eur-run','euraxess');
 const status=(await call('/status')).data;assert.equal(status.sources[0].stale,true);assert.equal(status.runs.length,2);
});
test('expired lease fences old runner, atomic rollback leaves no partial receipt or index',async(t)=>{
 const {call,db}=await setup(t);await start(call);await db.query("UPDATE leases SET expires_at='2000-01-01'");
 assert.equal((await call('/ingest',payload())).status,409);await start(call,'run2');
 assert.equal((await call('/ingest',payload(sample(),'b2','topic','run1'))).status,409);
 assert.equal((await call('/ingest',payload(sample(),'b3','topic','run2'))).status,200);
 assert.equal((await db.query('SELECT count(*)::int n FROM opportunities')).rows[0].n,1);
 // Exercise rollback after a real trigger failure within batch, as D1.batch does.
 await assert.rejects(db.transaction(async tx=>{ await tx.query("INSERT INTO ingest_batches VALUES('bad','run2','eu-funding','hash',now())"); await tx.query('THIS IS INVALID SQL'); }));
 assert.equal((await db.query("SELECT count(*)::int n FROM ingest_batches WHERE batch_id='bad'")).rows[0].n,0);
});

test('new sources can import, filter, record history and complete bootstrap independently',async(t)=>{
 const {call}=await setup(t);
 const sourceIds=['nrfu','humboldt','ems','scienceforukraine'];
 const status=await call('/status');
 assert.equal(status.data.sources.length,11);
 for(const source of sourceIds){
   const run='run-'+source;
   const started=await call('/runs/start',{run_id:run,source_id:source});
   assert.equal(started.status,200);assert.equal(started.data.run.initial_import,true);
   const data=sample();data.kind=source==='ems'||source==='scienceforukraine'?'conference':'grant';
   if(source==='nrfu')data.document_sha256='a'.repeat(64);
   const packet={run_id:run,source_id:source,batch_id:run+':one',records:[{external_id:'same-external-id',data,raw:'synthetic test source'}]};
   assert.equal((await call('/ingest',packet)).status,200);
   assert.equal((await call('/ingest',packet)).data.replayed,true);
   data.deadlines[0].value='2027-03-15';
   if(source==='nrfu')data.document_sha256='b'.repeat(64);
   assert.equal((await call('/ingest',{...packet,batch_id:run+':two'})).status,200);
   const results=await call('/opportunities?source='+source);
   assert.equal(results.data.total,1);assert.equal(results.data.items[0].has_changes,true);
   if(source==='nrfu')assert.ok((await call('/opportunities/'+results.data.items[0].id)).data.changes.some((change:any)=>change.field==='document_sha256'));
   assert.equal((await call('/runs/finish',{run_id:run,state:'success',error:null,cursor:'0'})).status,200);
   const next=await call('/runs/start',{run_id:run+'-repeat',source_id:source});
   assert.equal(next.data.run.initial_import,false);
 }
 assert.equal((await call('/opportunities')).data.total,4);
 assert.equal((await call('/opportunities?source=other')).status,400);
});

test('postdoc migration preserves older records and supports field search, history and coverage',async(t)=>{
 const {sql,call}=await setup(t,2);
 await start(call);assert.equal((await call('/ingest',payload())).status,200);
 const old=await sql.query('SELECT id,data,updated_at FROM opportunities');
 await sql.exec(readFileSync(new URL('../migrations/neon/003_postdoc_sources.sql',import.meta.url),'utf8'));
 assert.deepEqual((await sql.query('SELECT id,data,updated_at FROM opportunities')).rows,old.rows);
 assert.equal((await call('/status')).data.sources.length,11);
 await start(call,'eur','euraxess');
 const data=sample();data.kind='postdoc';data.title='Research fellowship';data.description='New position';data.topics=[];
 data.research_fields=[{id:'298',label:'Mathematics'},{id:'301',label:'Applied mathematics'},{id:null,label:'Original label'}];
 data.researcher_profiles=[{id:'447',label:'First Stage Researcher (R1)'}];
 const packet={source_id:'euraxess',run_id:'eur',batch_id:'e1',records:[{external_id:'42',data,raw:'synthetic test source'}]};
 assert.equal((await call('/ingest',packet)).status,200);assert.equal((await call('/ingest',packet)).data.replayed,true);
 assert.equal((await call('/opportunities?research_field=298')).data.total,1);
 assert.equal((await call('/opportunities?research_field=301&q=Mathematics')).data.total,1);
 assert.equal((await call('/opportunities?research_field=164')).data.total,0);
 assert.equal((await call('/opportunities?research_field=bad')).status,400);
 const entry=(await call('/opportunities?source=euraxess')).data.items[0];
 assert.equal((await call('/opportunities/'+entry.id)).data.opportunity.research_fields.length,3);
 data.research_fields=[{id:'301',label:'Applied mathematics'}];
 assert.equal((await call('/ingest',{...packet,batch_id:'e2'})).status,200);
 assert.equal((await call('/opportunities?research_field=298')).data.total,0);
 assert.ok((await call('/opportunities/'+entry.id)).data.changes.some((change:any)=>change.field==='research_fields'));
 const finish={run_id:'eur',state:'partial',error:'http_403:list_page_1',cursor:'0',coverage:{coverage_scope:'first_page',reported_total:6743,scanned_unique:10,matched_postdoc:5,details_verified:3,capped:false,complete:false}};
 assert.equal((await call('/runs/finish',{...finish,coverage:{...finish.coverage,complete:true}})).status,400);
 assert.equal((await call('/runs/finish',finish)).status,200);
 assert.deepEqual((await call('/runs/eur')).data.run.coverage,finish.coverage);
 assert.equal((await call('/runs/finish',finish)).data.replayed,true);
 await start(call,'norway','jobbnorge');
 const metadata={...sample(),kind:'postdoc',description_scope:'summary'};
 assert.equal((await call('/ingest',{source_id:'jobbnorge',run_id:'norway',batch_id:'j1',records:[{external_id:'42',data:metadata,raw:'synthetic metadata'}]})).status,200);
 assert.equal((await call('/opportunities?source=jobbnorge')).data.items[0].description_scope,'summary');
});
