import { createServer } from 'node:http';
import { Readable } from 'node:stream';
import api from '../api/index.ts';

createServer(async (req,res)=>{
  try{
    const url=new URL(req.url??'/','http://127.0.0.1:8787');
    const method=req.method??'GET';
    const init:RequestInit&{duplex?:'half'}={method,headers:req.headers as HeadersInit};
    if(method!=='GET'&&method!=='HEAD'){
      init.body=Readable.toWeb(req) as ReadableStream<Uint8Array>;init.duplex='half';
    }
    const response=await api.fetch(new Request(url,init));
    res.writeHead(response.status,Object.fromEntries(response.headers.entries()));
    res.end(Buffer.from(await response.arrayBuffer()));
  }catch{res.writeHead(500);res.end('Internal error');}
}).listen(8787,'127.0.0.1',()=>console.log('API: http://127.0.0.1:8787'));
