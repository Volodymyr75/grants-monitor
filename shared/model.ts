export const statuses = ['announced','forthcoming','open','closed','cancelled','unknown'] as const;
export const kinds = ['grant','postdoc','conference'] as const;
export type Deadline = { stage: string; value: string|null; timezone: string|null; precision: 'date'|'datetime'|'unknown'; original: string|null };
export type TaxonomyValue = { id: string|null; label: string };
export type Opportunity = {
 title: string; description: string; summary: string|null; kind: typeof kinds[number]; organizer: string|null;
 programme: string|null; topics: string[]; source_status: typeof statuses[number]; published_at: string|null; opens_at: string|null;
 primary_url: string; funding: {amount_min:number|null; amount_max:number|null; total_budget:number|null; currency:string|null; original:string|null};
 eligibility: {text:string|null; applicant_type:string|null; geography:string|null; evidence_url:string|null}; deadlines: Deadline[];
 document_sha256?: string;
 research_fields?: TaxonomyValue[]; researcher_profiles?: TaxonomyValue[]; description_scope?: 'summary';
};
export class InputError extends Error {}
export function required(value: unknown, max=200): string {
 if(typeof value!=='string' || !value.trim() || value.length>max) throw new InputError('Некоректне або надто довге поле.');
 return value;
}
function nullable(v: unknown,max=20000): string|null { return v===null ? null : required(v,max); }
function date(v: unknown): string|null {
 const s=nullable(v,50); if(s!==null && (!/^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))?$/.test(s)||!Number.isFinite(Date.parse(s))||!Number.isFinite(Date.parse(s.slice(0,10)))||new Date(s.slice(0,10)).toISOString().slice(0,10)!==s.slice(0,10))) throw new InputError('Некоректна дата.'); return s;
}
export function safeUrl(v: unknown): string {
 const s=required(v,2000); let u: URL; try {u=new URL(s);}catch{throw new InputError('Некоректне посилання.');}
 if(!['https:','http:'].includes(u.protocol)||u.username||u.password) throw new InputError('Дозволено лише HTTP(S) посилання.'); return s;
}
function taxonomy(v: unknown): TaxonomyValue[] {
 if(!Array.isArray(v)||v.length>80)throw new InputError('Некоректна галузева класифікація.');
 const values=v.map(item=>{
  if(!item||typeof item!=='object')throw new InputError('Некоректна галузева класифікація.');
  const id=item.id===null?null:required(item.id,20);
  if(id!==null&&!/^\d+$/.test(id))throw new InputError('Некоректний ідентифікатор галузі.');
  return {id,label:required(item.label,300)};
 });
 return [...new Map(values.map(item=>[JSON.stringify(item),item])).values()].sort((a,b)=>a.label.localeCompare(b.label)||String(a.id).localeCompare(String(b.id)));
}
export function validateOpportunity(v: unknown): Opportunity {
 if(!v||typeof v!=='object') throw new InputError('Потрібен об’єкт запису.');
 const x=v as Opportunity;
 if(!kinds.includes(x.kind)||!statuses.includes(x.source_status)) throw new InputError('Невідомий тип або статус.');
 if(!Array.isArray(x.topics)||x.topics.length>80||!Array.isArray(x.deadlines)||x.deadlines.length>20) throw new InputError('Некоректний список тем або строків.');
 const stages=new Set<string>();
 const deadlines=x.deadlines.map(d=>{
  const stage=required(d.stage,100); if(stages.has(stage)) throw new InputError('Етапи строків мають бути унікальні.'); stages.add(stage);
  const value=date(d.value); if(!['date','datetime','unknown'].includes(d.precision)||(d.precision==='date'&&value?.length!==10)||(d.precision==='datetime'&&!value?.includes('T'))||(d.precision==='unknown'&&value!==null)) throw new InputError('Точність дати не відповідає значенню.');
  return {stage,value,precision:d.precision,timezone:nullable(d.timezone,100),original:nullable(d.original,1000)};
 });
 if(!x.funding||!x.eligibility) throw new InputError('Потрібні funding та eligibility, невідомі поля — null.');
 if(x.document_sha256!==undefined&&(typeof x.document_sha256!=='string'||!/^[a-f0-9]{64}$/.test(x.document_sha256)))throw new InputError('Некоректний відбиток документа.');
 if(x.description_scope!==undefined&&x.description_scope!=='summary')throw new InputError('Некоректна повнота опису.');
 const number=(v:unknown)=>{if(v===null)return null;if(typeof v!=='number'||!Number.isFinite(v)||v<0)throw new InputError('Некоректна сума.');return v;};
 return {title:required(x.title,1000),description:required(x.description,50000),summary:nullable(x.summary,3000),kind:x.kind,
 ...(x.document_sha256!==undefined?{document_sha256:x.document_sha256}:{}),
 ...(x.research_fields!==undefined?{research_fields:taxonomy(x.research_fields)}:{}),
 ...(x.researcher_profiles!==undefined?{researcher_profiles:taxonomy(x.researcher_profiles)}:{}),
 ...(x.description_scope!==undefined?{description_scope:x.description_scope}:{}),
 organizer:nullable(x.organizer,1000),programme:nullable(x.programme,1000),topics:x.topics.map(t=>required(t,200)).sort(),source_status:x.source_status,
 published_at:date(x.published_at),opens_at:date(x.opens_at),primary_url:safeUrl(x.primary_url),deadlines,
 funding:{amount_min:number(x.funding.amount_min),amount_max:number(x.funding.amount_max),total_budget:number(x.funding.total_budget),currency:nullable(x.funding.currency,10),original:nullable(x.funding.original)},
 eligibility:{text:nullable(x.eligibility.text),applicant_type:nullable(x.eligibility.applicant_type,200),geography:nullable(x.eligibility.geography,1000),evidence_url:x.eligibility.evidence_url===null?null:safeUrl(x.eligibility.evidence_url)}};
}
// Date-only deadlines remain open throughout that calendar day. Unknown time zones are not invented.
export function computedStatus(x:Opportunity, now=new Date().toISOString()): string {
 if(x.source_status==='cancelled'||x.source_status==='closed')return x.source_status;
 if(x.opens_at && x.opens_at>now.slice(0,x.opens_at.length))return 'forthcoming';
 const known=x.deadlines.filter(d=>d.value!==null);
 if(known.length===x.deadlines.length && known.length && known.every(d=>d.value! < now.slice(0,d.value!.length)))return 'closed';
 return x.source_status;
}
