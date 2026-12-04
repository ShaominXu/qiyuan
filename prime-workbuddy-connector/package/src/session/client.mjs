import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import {createHash,randomUUID} from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {projectRoot as root} from '../paths.mjs';
import {pythonEnvironment} from '../install/prepare-runtime.mjs';
const execute=promisify(execFile);
let attached;
const digest=value=>createHash('sha256').update(value).digest('hex');

async function configuration(){
  const file=path.resolve(process.env.QIYUAN_SUITE_SETTINGS||path.join(root,'suite-settings.json'));
  const raw=await fs.readFile(file),settings=JSON.parse(raw.toString('utf8').replace(/^\uFEFF/u,''));
  const directory=path.join(os.homedir(),'.prime-cli','sessions',digest(file).slice(0,24));
  const hash=createHash('sha256').update(raw).update(root);
  for(const name of ['profile.json','known_hosts']){
    try{hash.update(await fs.readFile(path.join(settings.state_dir,'credentials',name)));}
    catch(error){if(error.code!=='ENOENT')throw error;}
  }
  for(const name of ['session_client.py','session_service.py','session_agent.py','session_agent_bootstrap.py','session_channels.py','session_servo_remote.py','native_transform_remote.py','t1_speech_resource_remote.py','t1_motion_profile_remote.py','ssh_transport.py','suite_common.py'])hash.update(await fs.readFile(path.join(root,'components',name)));
  return {file,settings,directory,fingerprint:hash.digest('hex')};
}

export function localRequest(meta,method,url,body,timeout=125000){
  return new Promise((resolve,reject)=>{
    const raw=body===undefined?undefined:JSON.stringify(body);
    const req=http.request({host:'127.0.0.1',port:meta.port,path:url,method,
      headers:{'X-Session-Token':meta.token,'X-Session-Instance':meta.instance_id,'Content-Type':'application/json',...(raw?{'Content-Length':Buffer.byteLength(raw)}:{})}},response=>{
      const chunks=[];let size=0;
      response.on('data',chunk=>{size+=chunk.length;if(size>4*1024*1024)req.destroy(new Error('Session 回执过大'));else chunks.push(chunk);});
      response.on('error',reject);
      response.on('aborted',()=>reject(new Error('Session 回执中断')));
      response.on('end',()=>{
        try{
          const value=JSON.parse(Buffer.concat(chunks).toString('utf8'));
          if(response.statusCode!==200)throw new Error(value.error||'Session 请求失败');
          resolve(value);
        }catch(error){reject(error);}
      });
    });
    const timer=setTimeout(()=>req.destroy(new Error('Session 回执超时')),timeout);
    req.on('close',()=>clearTimeout(timer));req.on('error',reject);req.end(raw);
  });
}

async function attach(){
  const config=await configuration();
  let meta;
  try{
    meta=JSON.parse(await fs.readFile(path.join(config.directory,'manifest.json'),'utf8'));
    const health=await localRequest(meta,'GET','/v1/health',undefined,1000);
    if(health.fingerprint!==config.fingerprint||health.protocol!==1)throw Object.assign(new Error('Session 配置或代码已变化，请先停止旧 session'),{incompatible:true});
    return meta;
  }catch(error){if(error.incompatible)throw error;}
  const {stdout}=await execute(config.settings.python_path,['-B','-X','utf8',path.join(root,'components/session_client.py'),'ensure'],
    {env:{...pythonEnvironment(root),QIYUAN_SUITE_SETTINGS:config.file},windowsHide:true,timeout:130000,maxBuffer:1024*1024});
  meta=JSON.parse(stdout.trim());
  if(meta.ok===false)throw new Error(meta.error);
  return meta;
}

export async function session(){
  if(!attached)attached=attach().catch(error=>{attached=undefined;throw error;});
  return attached;
}

export async function sessionOperation(action,input,signal){
  signal?.throwIfAborted();
  const meta=await session();
  signal?.throwIfAborted();
  const request_id=randomUUID();
  let receipt;
  try{receipt=await localRequest(meta,'POST','/v1/operations',{request_id,action,input,timeout:120});}
  catch(error){throw Object.assign(new Error(`${error.message}；request_id=${request_id}；结果可能未知，不自动重发`),{request_id});}
  if(!receipt.ok)throw Object.assign(new Error(receipt.error+`; request_id=${request_id}`),{request_id});
  return receipt.result;
}

export async function manageSession(action,identifier){
  const {directory}=await configuration();
  if(action==='start')return sessionOperation('ready');
  let meta;
  try{meta=JSON.parse(await fs.readFile(path.join(directory,'manifest.json'),'utf8'));}
  catch(error){if(error.code==='ENOENT')return {running:false};throw error;}
  const route=action==='request-status'?'/v1/operations/'+encodeURIComponent(identifier):action==='stop'?'/v1/session/stop':'/v1/session';
  try{return await localRequest(meta,action==='stop'?'POST':'GET',route);}
  catch(error){if(error.code==='ECONNREFUSED')return {running:false};throw error;}
}
