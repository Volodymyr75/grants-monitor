"""Run with python3 -m collector.main. API and callback secrets stay in environment."""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from .adapters import ROOT, HTTP, SourceError, collect_sedia, collect_euraxess
from .additional import collect_nrfu, collect_humboldt, collect_ems, collect_sfu
from .postdoc import collect_university, collect_jobbnorge

ADAPTERS = {'sedia': collect_sedia, 'euraxess': collect_euraxess, 'nrfu': collect_nrfu,
            'humboldt': collect_humboldt, 'ems': collect_ems, 'scienceforukraine': collect_sfu,
            'university-postdoc': collect_university, 'jobbnorge': collect_jobbnorge}


def api_request(http, base, token, path, payload=None):
    data=json.dumps(payload,ensure_ascii=False).encode() if payload is not None else None
    return json.loads(http.request(base.rstrip('/')+'/api'+path,data,{'Authorization':'Bearer '+token,'Content-Type':'application/json'}))


def main():
    configs=json.loads((ROOT/'config/sources.json').read_text())
    parser=argparse.ArgumentParser()
    parser.add_argument('--probe', action='store_true',help='Fetch a small real sample; no API writes')
    parser.add_argument('--source',choices=['all', *(config['id'] for config in configs)],default='all')
    parser.add_argument('--output',default='reports/last-run.json')
    args=parser.parse_args()
    base=os.environ.get('API_URL','');token=os.environ.get('INGEST_TOKEN','')
    if not args.probe and (not base or len(token)<32):
        raise SystemExit('Set API_URL and INGEST_TOKEN (32+ characters).')
    if base and urlsplit(base).scheme!='https' and urlsplit(base).hostname not in ('localhost','127.0.0.1'):
        raise SystemExit('Remote API_URL must use HTTPS.')
    root_run=os.environ.get('RUN_ID') or str(uuid.uuid4())
    if not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,100}',root_run):raise SystemExit('Invalid RUN_ID')
    report={'run_id':root_run,'started_at':dt.datetime.now(dt.timezone.utc).isoformat(),'sources':[]}
    began=time.monotonic();api=HTTP(.2)
    for original in configs:
        if not original['enabled'] or args.source not in ('all',original['id']):continue
        config=original.copy();run_id=root_run+':'+config['id'];start=time.monotonic()
        result={'source_id':config['id'],'run_id':run_id,'state':'failed','records':0,'errors':[]}
        scope='first_page' if config.get('front_page_only') else 'feed_window' if config['id']=='kth' else 'catalog' if config['adapter'] in ('university-postdoc','jobbnorge') else 'batch'
        coverage=dict(coverage_scope=scope,reported_total=None,scanned_unique=None,matched_postdoc=None,
                      details_verified=None,capped=False,complete=False)
        started=False;cursor=None;http=HTTP(config['delay_seconds'])
        try:
            known=[]
            if args.probe:
                if config['adapter'] in ('sedia','euraxess') and not config.get('front_page_only'):
                    config.update(max_pages=1,detail_limit=2,page_size=2)
                elif config['adapter']=='university-postdoc':
                    config.update(max_pages=1,detail_limit=2)
                elif config['adapter']=='jobbnorge':
                    config.update(max_pages=1,page_size=100)
            else:
                response=api_request(api,base,token,'/runs/start',{'run_id':run_id,'source_id':config['id']})
                run=response['run'];cursor=run.get('cursor')
                if run['state']!='running':
                    result.update(state=run['state'],records=run['records'],replayed=True)
                    report['sources'].append(result);continue
                started=True
                known=api_request(api,base,token,'/runs/records?source_id='+config['id'])['results']
            adapter=ADAPTERS[config['adapter']]
            if config['adapter'] in ('euraxess','university-postdoc','jobbnorge'):
                records,cursor,errors,scanned,capped=adapter(config,http,known,cursor,coverage=coverage)
            else:
                records,cursor,errors,scanned,capped=adapter(config,http,known,cursor)
                coverage['capped']=capped
            result.update(errors=sorted(set(errors)),scanned=scanned,capped=capped)
            if not args.probe:
                for index in range(0,len(records),5):
                    batch=records[index:index+5]
                    # Bound by bytes too, not just count; a large source description goes alone.
                    parts=[];part=[];size=0
                    for record in batch:
                        length=len(json.dumps(record,ensure_ascii=False).encode())
                        if length>340000:raise SourceError('record_too_large')
                        if part and size+length>330000:parts.append(part);part=[];size=0
                        part.append(record);size+=length
                    if part:parts.append(part)
                    for part in parts:
                        digest=hashlib.sha256(json.dumps(part,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
                        api_request(api,base,token,'/ingest',{'run_id':run_id,'source_id':config['id'],'batch_id':run_id+':'+digest[:32],'records':part})
                        result['records']+=len(part)
            else:
                result.update(records=len(records),sample=records)
            result['state']='partial' if errors or capped else 'success'
        except Exception as e:
            # Do not log raw exceptions: an HTTP exception may contain a secret callback URL.
            result['errors'].append(str(e) if isinstance(e,SourceError) else 'collector_error')
        finally:
            if result['state']!='success':coverage['complete']=False
            result['coverage']=coverage
            if started:
                try:api_request(api,base,token,'/runs/finish',{'run_id':run_id,'state':result['state'],'error':result['errors'][0] if result['errors'] else ('coverage_capped' if result.get('capped') else None),'cursor':cursor,'coverage':coverage})
                except Exception:result['errors'].append('finish_failed');result['state']='failed'
            result.update(duration_seconds=round(time.monotonic()-start,2),requests=http.requests)
        report['sources'].append(result)
        print(json.dumps({k:v for k,v in result.items() if k!='sample'},ensure_ascii=False),flush=True)
    report['duration_seconds']=round(time.monotonic()-began,2)
    report['state']='success' if all(r['state']=='success' for r in report['sources']) else 'partial'
    output=Path(args.output);output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    summary=os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary,'a') as f:
            f.write('## Моніторинг грантів\n\n'+ '\n'.join(f"- {r['source_id']}: {r['state']}, {r['records']} записів, {r['duration_seconds']} с" for r in report['sources'])+'\n')
    callback=os.environ.get('MAKE_CALLBACK_URL');key=os.environ.get('MAKE_CALLBACK_KEY')
    if callback and not args.probe:
        if not callback.startswith('https://') or not key:
            print('callback_configuration_error');report['state']='partial'
        else:
            try:
                # Make Custom Webhook API-key authentication; never accept callback URLs from dispatch input.
                api.request(callback,json.dumps({k:v for k,v in report.items() if k!='sample'}).encode(),{'Content-Type':'application/json','x-make-apikey':key})
            except Exception:print('callback_failed');report['state']='partial'
    return 0 if report['state']=='success' else 1


if __name__=='__main__':
    sys.exit(main())
