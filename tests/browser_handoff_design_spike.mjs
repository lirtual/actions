import {spawn,execFileSync} from 'node:child_process';
import {once} from 'node:events';
import {createServer} from 'node:http';
import {mkdtemp,readFile,rm,lstat} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import assert from 'node:assert/strict';
import readline from 'node:readline';
const base=await mkdtemp(join(tmpdir(),'synthetic-browser-dual-'));
const bin=process.argv[2];
const clients=[];
let ws,server;
const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function bounded(p,label,ms=30000){
 let t;try{return await Promise.race([p,new Promise((_,j)=>{t=setTimeout(()=>j(Error(label+' timeout')),ms)})])}finally{clearTimeout(t)}
}
async function mcp(args){
 const p=spawn(bin,args,{stdio:['pipe','pipe','ignore']});
 clients.push(p);
 const pending=new Map();let id=0;
 readline.createInterface({input:p.stdout}).on('line',s=>{try{const v=JSON.parse(s);if(pending.has(v.id)){pending.get(v.id)(v);pending.delete(v.id)}}catch{}});
 const send=v=>p.stdin.write(JSON.stringify(v)+'\n');
 async function req(method,params={}){
  const n=++id;
  const res=await bounded(new Promise(resolve=>{pending.set(n,resolve);send({jsonrpc:'2.0',id:n,method,params})}),method,60000);
  assert(!res.error,method+' protocol error');
  return res.result;
 }
 await req('initialize',{protocolVersion:'2024-11-05',capabilities:{},clientInfo:{name:'design-spike',version:'1'}});
 send({jsonrpc:'2.0',method:'notifications/initialized'});
 return {p,req,async tools(){const list=[];let cursor;do{const r=await req('tools/list',cursor?{cursor}:{});list.push(...r.tools);cursor=r.nextCursor}while(cursor);return list},async tool(name,args={}){const r=await req('tools/call',{name,arguments:args});if(r.isError){console.log('Synthetic tool error:',name,JSON.stringify(r.content).slice(0,1000));throw Error(name+' tool error')}return r}};
}
async function pageIdFor(client,url){
 const result=await client.tool('list_pages');
 const pages=result.structuredContent?.pages;
 const p=Array.isArray(pages)?pages.find(x=>x.url===url):undefined;
 if(Number.isInteger(p?.id))return p.id;
 for(const item of result.content??[]){
  if(item.type!=='text')continue;
  for(const line of item.text.split('\n')){
   const m=line.match(/^\s*(\d+)\s*:\s*/);
   if(m&&line.includes(url))return Number(m[1]);
  }
 }
 console.log('Synthetic list_pages output:',JSON.stringify(result).slice(0,1500));
 throw Error('Could not resolve fixture page ID');
}
const config=['--headless','--categoryPwa','--categoryExtensions','--categoryWebauthn','--no-usage-statistics','--no-performance-crux'];
try{
 server=createServer((req,res)=>{res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'});res.end('<!doctype html><title>Fixture</title><label>Test entry<input id="entry"></label><p>synthetic handoff</p>')});
 server.listen(0,'127.0.0.1');await once(server,'listening');
 const url='http://127.0.0.1:'+server.address().port+'/';
 const baseline=await mcp([...config,'--userDataDir='+join(base,'baseline')]);
 const a=await baseline.tools();
 await baseline.tool('new_page',{url});
 const baselineId=await pageIdFor(baseline,url);
 await baseline.tool('take_snapshot',{pageId:baselineId});
 console.log('Baseline pipe snapshot: PASS');
 await baseline.tool('close_browser').catch(()=>{});
 baseline.p.stdin.end();await bounded(once(baseline.p,'exit'),'baseline stop',10000);
 const profile=join(base,'managed');
 const dual=await mcp([...config,'--userDataDir='+profile,'--chromeArg=--remote-debugging-port=0','--chromeArg=--remote-debugging-address=127.0.0.1']);
 const b=await dual.tools();
 assert.deepEqual(b,a);
 console.log('Unchanged official tool catalog:',b.length);
 await dual.tool('new_page',{url});
 const pageId=await pageIdFor(dual,url);
 let port;
 for(let i=0;i<30;i++){try{port=Number((await readFile(join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]);if(port>0)break}catch{}await delay(100)}
 assert(port>0,'No simultaneous CDP endpoint');
 const endpoint='http://127.0.0.1:'+port;
 const listeners=execFileSync('ss',['-ltnH'],{encoding:'utf8'}).split('\n').map(l=>l.trim().split(/\s+/)[3]).filter(a=>a?.endsWith(':'+port));
 assert(listeners.length>0&&listeners.every(a=>a==='127.0.0.1:'+port||a==='[::1]:'+port),'Non-loopback debug listener');
 console.log('Debug endpoint loopback-only PASS');
 const pages=await (await fetch(endpoint+'/json/list')).json();
 const page=pages.find(x=>x.type==='page'&&x.url===url);
 assert(page&&new URL(page.webSocketDebuggerUrl).hostname==='127.0.0.1');
 ws=new WebSocket(page.webSocketDebuggerUrl);
 await bounded(once(ws,'open'),'CDP open');
 let seq=0;const pending=new Map();let frameResolve,frameCount=0,frameBytes=0;
 ws.addEventListener('message',e=>{
  const msg=JSON.parse(e.data);
  if(msg.id&&pending.has(msg.id)){pending.get(msg.id)(msg);pending.delete(msg.id)}
  if(msg.method==='Page.screencastFrame'){
   frameCount++;frameBytes=Math.max(frameBytes,Buffer.from(msg.params.data,'base64').length);
   ws.send(JSON.stringify({id:++seq,method:'Page.screencastFrameAck',params:{sessionId:msg.params.sessionId}}));
   frameResolve?.();
  }
 });
 async function cdp(method,params={}){
  const id=++seq;
  const r=await bounded(new Promise(resolve=>{pending.set(id,resolve);ws.send(JSON.stringify({id,method,params}))}),method);
  assert(!r.error,method+' CDP error');return r.result;
 }
 await cdp('Runtime.evaluate',{expression:"document.getElementById('entry').focus()"});
 await cdp('Input.insertText',{text:'handoff-中文-marker'});
 const direct=await cdp('Runtime.evaluate',{expression:"document.getElementById('entry').value",returnByValue:true});
 assert.equal(direct.result.value,'handoff-中文-marker');
 const readback=await dual.tool('evaluate_script',{pageId,function:"() => document.getElementById('entry').value"});
 assert(JSON.stringify(readback).includes('handoff-中文-marker'),'MCP did not see Owner input');
 const snap=await dual.tool('take_snapshot',{pageId});
 assert(JSON.stringify(snap).includes('handoff-中文-marker'),'Snapshot did not contain input');
 console.log('Dual pipe snapshot: PASS');
 const frame=new Promise(resolve=>frameResolve=resolve);
 await cdp('Page.startScreencast',{format:'jpeg',quality:55,maxWidth:800,maxHeight:600,everyNthFrame:1});
 await bounded(frame,'first screencast frame');
 await cdp('Page.stopScreencast');
 assert(frameCount>0&&frameBytes>0);
 console.log('Same-page input read-back PASS; JPEG frame bytes:',frameBytes);
 ws.close();ws=undefined;
 const shot=await dual.tool('take_screenshot',{pageId});
 assert(shot.content.some(x=>x.type==='image'));
 console.log('Original pipe remains operational after handoff; native MCP image PASS');
 // The exact tested upstream version does not expose close_browser.
 const version=await (await fetch(endpoint+'/json/version')).json();
 assert.equal(new URL(version.webSocketDebuggerUrl).hostname,'127.0.0.1');
 ws=new WebSocket(version.webSocketDebuggerUrl);
 await bounded(once(ws,'open'),'browser-level CDP open');
 const closed=once(ws,'close');
 ws.send(JSON.stringify({id:1,method:'Browser.close'}));
 // A close command can disconnect before replying. Confirm the effect below.
 await bounded(closed,'browser connection closed',15000);
 ws=undefined;
 dual.p.stdin.end();await bounded(once(dual.p,'exit'),'managed stop',15000);
 for(let i=0;i<30;i++){try{await fetch(endpoint+'/json/version',{signal:AbortSignal.timeout(300)});await delay(100)}catch{console.log('Managed stop closed local endpoint');break}if(i===29)throw Error('Endpoint still listening')}
 let locked=true;for(let i=0;i<30;i++){try{await lstat(join(profile,'SingletonLock'));await delay(100)}catch(e){if(e.code==='ENOENT'){locked=false;break}throw e}}
 assert(!locked,'Profile still locked after normal close');
 console.log('CDP Browser.close released profile lock PASS');
}finally{
 ws?.close();
 for(const p of clients){if(p.exitCode===null&&p.signalCode===null){const done=once(p,'exit');p.stdin.end();try{await bounded(done,'cleanup process',5000)}catch{p.kill('SIGTERM');try{await bounded(done,'cleanup termination',5000)}catch{p.kill('SIGKILL')}}}}
 if(server)server.close();
 await rm(base,{recursive:true,force:true,maxRetries:10,retryDelay:200});
}
