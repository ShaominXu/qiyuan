import {sessionOperation} from '../session/client.mjs';
const legacy=()=>process.env.PRIME_SESSION_MODE==='legacy';
const old=()=>import('./legacy-ssh-transport.mjs');

export async function robotEndpoint(port){
  if(legacy())return (await old()).robotEndpoint(port);
  return sessionOperation('endpoint',{port});
}
export async function runSshOperation(action,input,signal){
  if(legacy())return (await old()).runSshOperation(action,input,signal);
  return sessionOperation(action,input,signal);
}
export function closeSshTransport(){
  // Shared service owns transport lifetime. A CLI exit only releases its client.
  if(legacy())void old().then(module=>module.closeSshTransport());
}
