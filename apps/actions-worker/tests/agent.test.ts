import test from 'node:test';
import assert from 'node:assert/strict';
import {createActionDispatcher} from '../src/dispatch.ts';
import {digest} from '../src/bark.ts';

const version='33333333-3333-4333-8333-333333333333';
const invocation_id='11111111-1111-4111-8111-111111111111';
const sender='actions@notify.example.invalid';
const recipient='fixture@example.invalid';
const subject='[Event] Workflow Message';
function fixture(target:unknown=recipient,send:(message:unknown)=>Promise<any>=async()=>({messageId:'synthetic-id'})){
 const calls:unknown[]=[];
 const env={CF_VERSION_METADATA:{id:version},EMAIL_SENDER:sender,AGENT_EMAIL_TO:target,
  EMAIL:{async send(message:unknown){calls.push(message);return send(message);}}} as never;
 const api=createActionDispatcher(env);
 return {api,calls,async invoke(payload:Record<string,unknown>,extra:Record<string,unknown>={}){
  const contract=await api.getContract('agent.send');
  return api.execute('agent.send',{...payload,invocation_id,deployment_id:version,
   contract_digest:contract.contract_digest,input_digest:await digest(payload),...extra});
 }};
}
test('agent action sends only original message to configured recipient and fixed subject',async()=>{
 const f=fixture();
 assert.deepEqual((await f.api.listActions()).map(x=>x.action_id),['bark.send','email.send','agent.send']);
 const contract=await f.api.getContract('agent.send');
 assert.equal(JSON.stringify(contract).includes(recipient),false);
 assert.deepEqual((contract.manifest as any).input_schema.required,['message']);
 for(const message of ['hello','  中文\n第二行  ','a\n\nb']){
  const receipt=await f.invoke({message}) as any;
  assert.equal(receipt.status,'accepted');assert.equal(receipt.message_id,'synthetic-id');
  assert.deepEqual(f.calls.at(-1),{from:sender,to:recipient,subject,text:message});
 }
 assert.equal(f.calls.length,3);
});

test('agent validates original input, authorization and target change before native send',async()=>{
 const f=fixture();
 const other=fixture('other@example.invalid');
 const original=await f.api.getContract('agent.send');
 const changed=await other.api.getContract('agent.send');
 assert.notEqual(changed.contract_digest,original.contract_digest);
 assert.notEqual((changed.manifest as any).recipient_sha256,(original.manifest as any).recipient_sha256);
 assert.equal((original.manifest as any).recipient_sha256,await digest({to:recipient}));
 await assert.rejects(()=>other.api.getContract('agent.send',original.contract_digest),/unknown_contract/);
 assert.equal((await other.invoke({message:'ok'},{contract_digest:original.contract_digest})).status,'rejected');
 for(const bad of [{},{message:''},{message:' \n\t'},{message:42},{message:'中'.repeat(8192)},
  {message:'ok',to:'else@example.invalid'},{message:'ok',subject:'other'},{message:'ok',html:'x'}])
  assert.equal((await f.invoke(bad)).status,'rejected');
 for(const meta of [{input_digest:'0'.repeat(64)},{deployment_id:'0'.repeat(36)},{contract_digest:'0'.repeat(64)},{invocation_id:'bad'}])
  assert.equal((await f.invoke({message:'ok'},meta)).status,'rejected');
 const malformed={invocation_id,deployment_id:version,contract_digest:original.contract_digest,input_digest:'0'.repeat(64)};
 assert.equal((await f.api.execute('agent.send',{...malformed,message:1n})).status,'rejected');
 assert.equal(f.calls.length,0);
 assert.equal(other.calls.length,0);
 for(const target of [null,'','bad','x@example.invalid\n','x@example.invalid,y@example.invalid']){
  const absent=fixture(target);
  assert.equal((await absent.api.listActions()).some(x=>x.action_id==='agent.send'),false);
  await assert.rejects(()=>absent.api.getContract('agent.send'),/agent_not_configured/);
  assert.equal((await absent.api.execute('agent.send',{message:'ok',input_digest:await digest({message:'ok'})})).status,'rejected');
  assert.equal(absent.calls.length,0);
 }
});
test('agent distinguishes accepted, rejected, and indeterminate native effects without replay',async()=>{
 for(const [code,status] of [['E_RECIPIENT_SUPPRESSED','rejected'],['E_INTERNAL_SERVER_ERROR','unknown'],['UNREVIEWED','unknown']]){
  const f=fixture(recipient,async()=>{throw Object.assign(new Error('private text'),{code});});
  const result=await f.invoke({message:'message'}) as any;
  assert.equal(result.status,status);
  assert.equal(result.error_code,code==='UNREVIEWED'?undefined:code);
  assert.equal(JSON.stringify(result).includes('private text'),false);
  assert.equal(f.calls.length,1);
 }
 for(const value of [undefined,{}, {messageId:''},{messageId:' '},{messageId:42},{messageId:'x'.repeat(4096)}]){
  const f=fixture(recipient,async()=>value);
  assert.equal((await f.invoke({message:'message'})).status,'unknown');
  assert.equal(f.calls.length,1);
 }
});
