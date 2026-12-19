"""Import a real probe report into a staging/local API; never manufactures grant data."""
import json
import os
import sys
import uuid
from pathlib import Path
from collector.main import api_request
from collector.adapters import HTTP


def main():
    base=os.environ.get('API_URL','http://127.0.0.1:8787')
    token=os.environ.get('INGEST_TOKEN')
    if not token:raise SystemExit('Set INGEST_TOKEN')
    report=json.loads(Path('reports/last-run.json').read_text());http=HTTP(.2);count=0
    for source in report['sources']:
        records=source.get('sample',[])
        if not records:continue
        run='smoke-'+str(uuid.uuid4())
        api_request(http,base,token,'/runs/start',{'run_id':run,'source_id':source['source_id']})
        for i in range(0,len(records),2):
            packet={'run_id':run,'source_id':source['source_id'],'batch_id':run+':'+str(i),'records':records[i:i+2]}
            api_request(http,base,token,'/ingest',packet)
            assert api_request(http,base,token,'/ingest',packet)['replayed']
            count+=len(packet['records'])
        api_request(http,base,token,'/runs/finish',{'run_id':run,'state':'partial','error':'manual_probe','cursor':None})
    result=api_request(http,base,token,'/opportunities')
    assert result['total']>=count and count>0
    first=result['items'][0]
    assert api_request(http,base,token,'/opportunities/'+first['id'])['opportunity']['description']
    print(json.dumps({'imported_real_records':count,'catalog_total':result['total'],'replay':'passed','details':'passed'}))


if __name__=='__main__':main()
