import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {generateActionsConfig,verifyActionsSource,verifyActionsPreflight,inspectActionsDeployment,readLiveBindings,REQUIRED_KEYS} from './actions-release-guard.mjs';
const cfg=JSON.parse(readFileSync(new URL('../apps/actions-worker/wrangler.jsonc',import.meta.url)));
const version='33333333-3333-4333-8333-333333333333';
const deployments={deployments:[{versions:[{version_id:version,percentage:100}]}]};
const bindings=[{name:'CF_VERSION_METADATA',type:'version_metadata'},
 ...REQUIRED_KEYS.map(name=>({name,type:'secret_text'}))];
const secrets=REQUIRED_KEYS.map(name=>({name}));
const liveVariables=[
 {name:'ACCESS_AUD',type:'plain_text',text:'audience-id'},
 {name:'ACCESS_TEAM_DOMAIN',type:'plain_text',text:'team.example'},
 {name:'ADMIN_HOST',type:'plain_text',text:'admin.example'}
];
test('Private Provider source excludes Weixin Owner configs and future services',()=>{
 assert.equal(verifyActionsSource(cfg),true);
 assert.deepEqual(REQUIRED_KEYS,['BARK_DEVICE_KEY','BARK_ENCRYPTION_KEY']);
 assert.equal(cfg.d1_databases,undefined);
 assert.equal(cfg.vars,undefined);
 for(const p of [
  {secrets:{required:[...REQUIRED_KEYS,'WEIXIN_ENCRYPTION_KEY']}},
  {d1_databases:[{binding:'DB'}]},
  {vars:{ADMIN_HOST:'weixin.lirtual.dpdns.org'}},
  {routes:[{pattern:'example.net'}]},
  {workers_dev:true},{services:[{binding:'OLD'}]},{preview_urls:true},
  {secrets:{required:['BARK_DEVICE_KEY']}},{send_email:[]},
  {send_email:[{name:'EMAIL',allowed_sender_addresses:['other@example.invalid']}]},
  {send_email:[{name:'EMAIL',remote:true}]}]){
  assert.throws(()=>verifyActionsSource({...cfg,...p}),/blocked/);
 }
});
test('exact live Provider version and Bark bindings, while physical legacy secret still awaits T7',()=>{
 assert.equal(verifyActionsPreflight({activeVersions:deployments,settings:{bindings},secrets}),version);
 const legacy={name:'WEIXIN_ENCRYPTION_KEY',type:'secret_text'};
 assert.equal(verifyActionsPreflight({activeVersions:deployments,
  settings:{bindings:[...bindings,legacy]},secrets:[...secrets,{name:legacy.name}]}),version);
 for(const b of [bindings.slice(1),[...bindings,{name:'MCP_ACCESS_TOKEN',type:'secret_text'}],
  [...bindings,{name:'ACTIONS',type:'service'}],bindings.filter(x=>x.name!=='BARK_DEVICE_KEY')]){
  assert.throws(()=>verifyActionsPreflight({activeVersions:deployments,settings:{bindings:b},secrets}),/blocked/);
 }
 for(const items of [[],[{version_id:version,percentage:50}],
  [{version_id:version,percentage:100},{version_id:version,percentage:0}]]){
  assert.throws(()=>verifyActionsPreflight({
   activeVersions:{deployments:[{versions:items}]},settings:{bindings},secrets}),/blocked/);
 }
});
test('Cloudflare Provider audit reads only GET, never secret values',async()=>{
 let calls=0;
 const fake=async(url,init)=>{
  calls++;assert.equal(init.method,undefined);assert.equal(init.redirect,'manual');
  const result=url.endsWith('/settings')?{bindings}:url.endsWith('/secrets')?secrets:deployments;
  return {ok:true,json:async()=>({success:true,result})};
 };
 const env={CLOUDFLARE_ACCOUNT_ID:'a'.repeat(32),CLOUDFLARE_API_TOKEN:'fake'};
 assert.equal((await inspectActionsDeployment(env,version,fake)).version,version);
 assert.equal(calls,3);
 await assert.rejects(()=>inspectActionsDeployment(env,'44444444-4444-4444-8444-444444444444',fake),/drift/);
 await assert.rejects(()=>inspectActionsDeployment({},version,fake),/blocked/);
});

test('production release external actions use immutable commit SHAs', () => {
  const workflow = readFileSync(new URL('../.github/workflows/release-actions.yml', import.meta.url), 'utf8');
  const references = [...workflow.matchAll(/^\s*(?:-\s*)?uses:\s*([^\s#]+)/gm)]
    .map(match => match[1])
    .filter(reference => !reference.startsWith('./'));
  assert.ok(references.length > 0, 'expected third-party actions in release workflow');
  for (const reference of references) {
    assert.match(reference, /^[^@\s]+@[a-f0-9]{40}$/, `unlocked release action: ${reference}`);
  }
});

test('new live Provider requires exact Email sender while legacy preflight remains valid',()=>{
 const email={name:'EMAIL',type:'send_email',allowed_sender_addresses:['actions@notify.example.invalid']};
 const sender={name:'EMAIL_SENDER',type:'plain_text',text:email.allowed_sender_addresses[0]};
 const inspect=b=>verifyActionsPreflight({activeVersions:deployments,settings:{bindings:b},secrets},sender.text);
 assert.throws(()=>inspect([...bindings,email,sender,{name:'OWNER_EMAIL',type:'plain_text'}]),/retired OWNER_EMAIL/);
 assert.throws(()=>inspect(bindings),/blocked/);
 assert.equal(inspect([...bindings,email,sender]),version);
 assert.throws(()=>inspect([...bindings,email]),/blocked/);
 assert.throws(()=>inspect([...bindings,email,{...sender,text:'actions@notify.other.invalid'}]),/blocked/);
 assert.throws(()=>inspect([...bindings,sender,{...email,allowed_sender_addresses:[]}]),/blocked/);
 assert.throws(()=>inspect([...bindings,sender,email,{...email,name:'OTHER'}]),/blocked/);
});

test('generate one native binding and runtime sender from each approved domain',()=>{
 for(const domain of ['example.invalid','other.test']){
  const generated=generateActionsConfig(cfg,domain,[...liveVariables,{name:'OWNER_EMAIL',type:'plain_text',text:'old@example.invalid'}],'fixture@example.invalid');
  const sender='actions@notify.'+domain;
  assert.deepEqual(generated.vars,{ACCESS_AUD:'audience-id',ACCESS_TEAM_DOMAIN:'team.example',ADMIN_HOST:'admin.example',EMAIL_SENDER:sender,AGENT_EMAIL_TO:'fixture@example.invalid'});
  assert.deepEqual(generated.send_email,[{name:'EMAIL',allowed_sender_addresses:[sender]}]);
  assert.equal(verifyActionsPreflight({activeVersions:deployments,settings:{bindings:[
   ...bindings,{...generated.send_email[0],type:'send_email'},{name:'EMAIL_SENDER',type:'plain_text',text:sender}
  ]},secrets},sender),version);
 }
 for(const domain of [undefined,'','https://example.invalid','example.invalid.','a@b.invalid','a..invalid','-a.invalid','example.invalid:443',' x.invalid','UPPER.invalid','127.0.0.1','example.invalid\n'])
  assert.throws(()=>generateActionsConfig(cfg,domain,'fixture@example.invalid'),/EMAIL_DOMAIN/);
});

test('generated deployment preserves every live plaintext variable except OWNER_EMAIL',()=>{
 const generated=generateActionsConfig(cfg,'example.invalid',[...bindings,...liveVariables,{name:'EMAIL',type:'send_email'},{name:'EMAIL_SENDER',type:'plain_text',text:'old'},{name:'OWNER_EMAIL',type:'plain_text',text:'legacy'}],'fixture@example.invalid');
 assert.deepEqual(generated.vars,{ACCESS_AUD:'audience-id',ACCESS_TEAM_DOMAIN:'team.example',ADMIN_HOST:'admin.example',EMAIL_SENDER:'actions@notify.example.invalid',AGENT_EMAIL_TO:'fixture@example.invalid'});
 assert.throws(()=>generateActionsConfig(cfg,'example.invalid',undefined,'fixture@example.invalid'),/live Worker variables unavailable/);
 assert.throws(()=>generateActionsConfig(cfg,'example.invalid',[...liveVariables,{name:'OWNER_EMAIL',type:'secret_text'}],'fixture@example.invalid'),/retired Worker variable type drift/);
 assert.throws(()=>generateActionsConfig(cfg,'example.invalid',[...liveVariables,{name:'BROKEN',type:'plain_text'}],'fixture@example.invalid'),/live Worker variable inventory invalid/);
 assert.deepEqual(generateActionsConfig(cfg,'example.invalid',[...liveVariables,{name:'NEW_RUNTIME_FLAG',type:'plain_text',text:'enabled'},{name:'OWNER_EMAIL',type:'plain_text',text:'legacy'}],'fixture@example.invalid').vars,{ACCESS_AUD:'audience-id',ACCESS_TEAM_DOMAIN:'team.example',ADMIN_HOST:'admin.example',NEW_RUNTIME_FLAG:'enabled',EMAIL_SENDER:'actions@notify.example.invalid',AGENT_EMAIL_TO:'fixture@example.invalid'});
});
test('live binding fetch reads only Worker settings and returns metadata for config generation',async()=>{
 let seen;
 const fake=async(url,init)=>{seen={url,init};return {ok:true,json:async()=>({success:true,result:{bindings:[...liveVariables,{name:'OWNER_EMAIL',type:'plain_text',text:'legacy'}]}})}};
 const result=await readLiveBindings({CLOUDFLARE_ACCOUNT_ID:'a'.repeat(32),CLOUDFLARE_API_TOKEN:'fake'},fake);
 assert.equal(seen.init.method,undefined);
 assert.equal(seen.init.redirect,'manual');
 assert.equal(result.some(x=>x.name==='OWNER_EMAIL'),true);
 await assert.rejects(()=>readLiveBindings({},fake),/blocked/);
});

test('new generated Provider binds the approved recipient and requires exact readback',()=>{
 const to='fixture@example.invalid';
 const sender='actions@notify.example.invalid';
 const email={name:'EMAIL',type:'send_email',allowed_sender_addresses:[sender]};
 const live=[...bindings,email,{name:'EMAIL_SENDER',type:'plain_text',text:sender}];
 const g=generateActionsConfig(cfg,'example.invalid',[{name:'AGENT_EMAIL_TO',type:'plain_text',text:'old@example.invalid'}],to);
 assert.equal(g.vars.AGENT_EMAIL_TO,to);
 for(const invalid of [undefined,'','two@example.invalid,x@example.invalid','bad','x@example.invalid\n'])
  assert.throws(()=>generateActionsConfig(cfg,'example.invalid',[],invalid),/AGENT_EMAIL_TO/);
 assert.equal(verifyActionsPreflight({activeVersions:deployments,settings:{bindings:live},secrets}),version);
 const verify=b=>verifyActionsPreflight({activeVersions:deployments,settings:{bindings:b},secrets},sender,to);
 assert.throws(()=>verify(live),/recipient/);
 assert.throws(()=>verify([...live,{name:'AGENT_EMAIL_TO',type:'plain_text',text:'other@example.invalid'}]),/recipient/);
 assert.equal(verify([...live,{name:'AGENT_EMAIL_TO',type:'plain_text',text:to}]),version);
});
