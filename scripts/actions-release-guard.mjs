import {readFileSync,writeFileSync} from 'node:fs';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import {senderForDomain,isEmailSender,agentEmailRecipient,isAgentEmailRecipient} from '../apps/actions-worker/src/email-config.ts';
export function parsePublishedVersion(log){
 const found=[...String(log).matchAll(/(?:^|\n)(?:Current )?Version ID:\s*([0-9a-f-]{36})/gi)]
   .map(m=>m[1]);
 if(found.length!==1||!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(found[0]))
  throw Error('Actions release blocked: ambiguous Wrangler version log');
 return found[0];
}
export const REQUIRED_KEYS=Object.freeze(['BARK_DEVICE_KEY','BARK_ENCRYPTION_KEY']);
export const RETIRED_VARIABLES=Object.freeze(['OWNER_EMAIL']);
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const fail=why=>{throw Error('Actions release blocked: '+why);};
// Legacy reviewed versions may have a native sender restriction without the
// runtime variable; new versions must prove the exact generated configuration.
export function emailBindingSender(bindings,expectedSender){
 const email=bindings.filter(b=>b?.name==='EMAIL'||b?.type==='send_email');
 const vars=bindings.filter(b=>b?.name==='EMAIL_SENDER');
 if(!email.length&&!vars.length&&expectedSender===undefined)return undefined;
 const b=email[0],sender=b?.allowed_sender_addresses?.[0];
 if(email.length!==1||b.name!=='EMAIL'||b.type!=='send_email'||
    !Array.isArray(b.allowed_sender_addresses)||b.allowed_sender_addresses.length!==1||
    !isEmailSender(sender)||b.destination_address!==undefined||b.allowed_destination_addresses!==undefined||
    vars.length>1||vars.length===1&&(vars[0].type!=='plain_text'||vars[0].text!==sender)||
    expectedSender!==undefined&&(sender!==expectedSender||vars.length!==1))
  fail('native Email binding or runtime sender mismatch');
 return sender;
}
// Old retained versions may predate the Agent Action. An upgrade must prove
// its fixed recipient exactly; rollback checks the retained binding itself.
export function agentBindingRecipient(bindings,expectedRecipient){
 const recipients=bindings.filter(b=>b?.name==='AGENT_EMAIL_TO');
 if(!recipients.length&&expectedRecipient===undefined)return undefined;
 if(recipients.length!==1||recipients[0].type!=='plain_text'||
    !isAgentEmailRecipient(recipients[0].text)||
    expectedRecipient!==undefined&&recipients[0].text!==expectedRecipient)
  fail('Agent recipient binding mismatch');
 return recipients[0].text;
}
export function verifyActionsSource(c){
 if(c?.name!=='cloudflare-actions'||c.main!=='src/index.ts'||
   c.workers_dev!==false||c.preview_urls!==false||
   c.version_metadata?.binding!=='CF_VERSION_METADATA'||c.routes?.length||
   c.route||c.d1_databases?.length||c.services?.length||c.workflows?.length||
   c.vars!==undefined||c.send_email!==undefined||
   JSON.stringify([...(c.secrets?.required??[])].sort())!==
     JSON.stringify([...REQUIRED_KEYS].sort()))
  fail('reviewed private Provider source/config not proven');
 return true;
}
export function generateActionsConfig(c,domain,liveBindings,agentRecipient){
 verifyActionsSource(c);
 const sender=senderForDomain(domain);
 const recipient=agentEmailRecipient(agentRecipient);
 if(!Array.isArray(liveBindings))fail('live Worker variables unavailable');
 const vars={};
 for(const b of liveBindings){
  if(RETIRED_VARIABLES.includes(b?.name)){
   if(b.type!=='plain_text')fail('retired Worker variable type drift');
   continue;
  }
  if(b?.name==='AGENT_EMAIL_TO'&&b.type!=='plain_text')fail('Agent recipient binding type drift');
  if(b?.type!=='plain_text')continue;
  if(typeof b.name!=='string'||typeof b.text!=='string'||Object.hasOwn(vars,b.name))
   fail('live Worker variable inventory invalid');
  vars[b.name]=b.text;
 }
 vars.EMAIL_SENDER=sender;
 vars.AGENT_EMAIL_TO=recipient;
 return {...c,vars,send_email:[{name:'EMAIL',allowed_sender_addresses:[sender]}]};
}
export async function readLiveBindings(env,fetcher=fetch){
 if(!/^[a-f0-9]{32}$/i.test(env.CLOUDFLARE_ACCOUNT_ID??'')||!env.CLOUDFLARE_API_TOKEN)
  fail('authenticated live binding read required');
 const url='https://api.cloudflare.com/client/v4/accounts/'+env.CLOUDFLARE_ACCOUNT_ID+'/workers/scripts/cloudflare-actions/settings';
 const res=await fetcher(url,{redirect:'manual',headers:{Authorization:'Bearer '+env.CLOUDFLARE_API_TOKEN,Accept:'application/json'},signal:AbortSignal.timeout(15000)});
 if(!res.ok)fail('live Worker binding read unavailable');
 const body=await res.json();
 if(body?.success!==true||!Array.isArray(body.result?.bindings))fail('live Worker binding response invalid');
 return body.result.bindings;
}
export function verifyActionsPreflight({activeVersions,settings,secrets},expectedSender,expectedRecipient){
 const v=activeVersions?.deployments?.[0]?.versions,b=settings?.bindings;
 if(!Array.isArray(v)||v.length!==1||v[0].percentage!==100||
   !UUID.test(v[0].version_id??'')||!Array.isArray(b)||!Array.isArray(secrets))
  fail('actual production Worker identity unavailable');
 for(const k of REQUIRED_KEYS)
  if(b.filter(x=>x.name===k&&x.type==='secret_text').length!==1||
     secrets.filter(x=>x.name===k).length!==1)fail('Bark binding absent: '+k);
 if(b.filter(x=>x.name==='CF_VERSION_METADATA'&&x.type==='version_metadata').length!==1||
    b.some(x=>x.type==='service'||x.name==='MCP_ACCESS_TOKEN'))
  fail('unexpected binding/identity');
 if(expectedSender!==undefined&&b.some(x=>x.name==='OWNER_EMAIL'))
  fail('retired OWNER_EMAIL binding remains');
 emailBindingSender(b,expectedSender);
 agentBindingRecipient(b,expectedRecipient);
 return v[0].version_id;
}
export async function inspectActionsDeployment(env,expected,fetcher=fetch,expectedSender,expectedRecipient){
 if(!/^[a-f0-9]{32}$/i.test(env.CLOUDFLARE_ACCOUNT_ID??'')||
    !env.CLOUDFLARE_API_TOKEN||!UUID.test(expected??''))
  fail('authenticated exact-version readback required');
 const root='https://api.cloudflare.com/client/v4/accounts/'+
   env.CLOUDFLARE_ACCOUNT_ID+'/workers/scripts/cloudflare-actions';
 const get=async p=>{
  const res=await fetcher(root+p,{redirect:'manual',headers:{
   Authorization:'Bearer '+env.CLOUDFLARE_API_TOKEN,Accept:'application/json'},
   signal:AbortSignal.timeout(15000)});
  if(!res.ok)fail('Cloudflare readback unavailable');
  const body=await res.json();
  if(body?.success!==true||body.result==null)fail('Cloudflare response invalid');
  return body.result;
 };
 const [activeVersions,settings,secrets]=await Promise.all([
  get('/deployments?per_page=1'),get('/settings'),get('/secrets')]);
 const actual=verifyActionsPreflight({activeVersions,settings,secrets},expectedSender,expectedRecipient);
 if(actual.toLowerCase()!==expected.toLowerCase())fail('active version drift');
 return {version:actual,emailSender:emailBindingSender(settings.bindings,expectedSender),
  hasSenderVariable:settings.bindings.some(b=>b.name==='EMAIL_SENDER'),
  agentRecipient:agentBindingRecipient(settings.bindings,expectedRecipient)};
}
if(process.argv[1]&&pathToFileURL(resolve(process.argv[1])).href===import.meta.url){
 (async()=>{
  const c=JSON.parse(readFileSync(fileURLToPath(
   new URL('../apps/actions-worker/wrangler.jsonc',import.meta.url)),'utf8'));
  verifyActionsSource(c);
  if(process.argv[2]==='generate'){
   const generated=generateActionsConfig(c,process.argv[3]??process.env.EMAIL_DOMAIN,process.argv[4]==='--dry-run'?[]:await readLiveBindings(process.env),process.argv[4]==='--dry-run'?'fixture@example.invalid':process.env.AGENT_EMAIL_TO);
   writeFileSync(fileURLToPath(new URL('../apps/actions-worker/wrangler.generated.jsonc',import.meta.url)),JSON.stringify(generated,null,2)+'\n');
  }else if(process.argv[2]==='version'){
   if(!process.argv[3])fail('missing reviewed deploy log');
   console.log(parsePublishedVersion(readFileSync(resolve(process.argv[3]),'utf8')));
  }else if(process.argv[2]==='readback')
   console.log('Reviewed Provider '+(await inspectActionsDeployment(process.env,process.env.EXPECTED_VERSION_ID,fetch,process.env.ACTIONS_MAINTENANCE_OPERATION==='rollback'?undefined:senderForDomain(process.env.EMAIL_DOMAIN),process.env.ACTIONS_MAINTENANCE_OPERATION==='rollback'?undefined:agentEmailRecipient(process.env.AGENT_EMAIL_TO))).version);
  else if(!process.argv[2]||process.argv[2]==='source')
   console.log('Private Provider source reviewed; no production change');
  else fail('unsupported mode');
 })().catch(e=>{console.error(e.message);process.exitCode=1});
}
