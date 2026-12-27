// One deployment domain determines both the native binding and runtime sender.
export function senderForDomain(domain: unknown): string {
 if(typeof domain!=='string'||domain.length>239||domain!==domain.trim()||domain!==domain.toLowerCase()||
    !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(domain))
  throw Error('EMAIL_DOMAIN must be a lowercase DNS domain without a scheme, port or trailing dot');
 return 'actions@notify.'+domain;
}
export function isEmailSender(sender: unknown): sender is string {
 if(typeof sender!=='string'||!sender.startsWith('actions@notify.'))return false;
 try{return senderForDomain(sender.slice('actions@notify.'.length))===sender;}catch{return false;}
}

/** Fixed recipient must be one address, with no surrounding whitespace or control characters. */
export function isAgentEmailRecipient(value:unknown):value is string{
 return typeof value==='string'&&value.length<=254&&/^[^\s@,;<>\x00-\x1f\x7f]+@[^\s@,;<>\x00-\x1f\x7f]+$/.test(value);
}
export function agentEmailRecipient(value:unknown):string{
 if(!isAgentEmailRecipient(value))throw Error('AGENT_EMAIL_TO must be one valid recipient address');
 return value;
}
