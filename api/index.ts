import { database } from '../server/db.ts';
import { handle } from '../server/api.ts';

// Small, per-instance rate limiter. No persistent user/IP tracking.
const limits=new Map<string,{count:number;expires:number}>();
function rateAllowed(request:Request) {
  const now=Date.now();
  const key=request.headers.get('x-vercel-forwarded-for')?.split(',')[0]?.trim()||'local';
  const current=limits.get(key);
  if(current&&current.expires>now){current.count++;return current.count<=60;}
  if(limits.size>=2048){for(const [ip,entry] of limits)if(entry.expires<=now)limits.delete(ip);}
  if(limits.size>=2048)return false;
  limits.set(key,{count:1,expires:now+60000});return true;
}

export default {
  async fetch(request:Request) {
    if(!rateAllowed(request))return Response.json({error:'Забагато запитів. Повторіть через хвилину.'},{status:429,headers:{'Cache-Control':'no-store','Retry-After':'60'}});
    try {return await handle(request,{DB:database(),INGEST_TOKEN:process.env.INGEST_TOKEN,STALE_HOURS:process.env.STALE_HOURS});}
    catch{return Response.json({error:'Базу даних не підключено.'},{status:503,headers:{'Cache-Control':'no-store'}});}
  },
};
