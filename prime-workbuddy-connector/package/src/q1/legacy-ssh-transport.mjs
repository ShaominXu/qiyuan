import fs from 'node:fs/promises';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {pythonEnvironment} from '../install/prepare-runtime.mjs';
import {DETECTION_TIMEOUT_MS} from '../install/install-timeouts.mjs';

import {projectRoot as root} from '../paths.mjs';
let starting, worker, sequence=0;
const waiting=new Map();

async function start(){
  const file=process.env.QIYUAN_SUITE_SETTINGS||path.join(root,'suite-settings.json');
  const settings=JSON.parse((await fs.readFile(file,'utf8')).replace(/^\uFEFF/u,''));
  if(!settings.python_path||settings.transport!=='ssh')throw new Error('请运行prime-cli setup 完成 SSH 配置');
  const child=spawn(settings.python_path,['-B','-X','utf8',path.join(root,'components/ssh_transport.py')],{
    cwd:root,windowsHide:true,shell:false,stdio:['pipe','pipe','pipe'],env:{...pythonEnvironment(root),QIYUAN_SUITE_SETTINGS:file}
  });
  worker=child;
  child.stdin.on('error',()=>{});
  let errors='';
  child.stderr.on('data',chunk=>{errors=(errors+chunk.toString()).slice(-2000);});
  const lines=createInterface({input:child.stdout});
  const result=await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{child.kill();reject(new Error('SSH 组件启动超过120秒'));},DETECTION_TIMEOUT_MS);
    lines.on('line',line=>{
      let value;try{value=JSON.parse(line);}catch{return;}
      if(value.ports){clearTimeout(timer);resolve(value);return;}
      const pending=waiting.get(value.id);
      if(pending){waiting.delete(value.id);clearTimeout(pending.timer);value.ok?pending.resolve(value.result):pending.reject(new Error(value.error||'SSH 连接失败'));}
    });
    const failed=()=>{
      clearTimeout(timer);
      if(worker===child){worker=null;starting=null;}
      const error=new Error('SSH 组件退出；未自动重发机器人指令。'+errors);
      reject(error);
      for(const [id,pending] of waiting){clearTimeout(pending.timer);pending.reject(error);waiting.delete(id);}
    };
    child.once('error',failed);child.once('exit',failed);
  });
  return {...result,child};
}

async function activeWorker(){
  if(!starting)starting=start().catch(error=>{starting=null;throw error;});
  const active=await starting;
  if(active.child!==worker||worker.exitCode!==null)throw new Error('SSH 组件已退出，请重新查询状态');
  return active;
}

function requestWorker(active,request,timeoutMessage){
  const id=++sequence;
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{waiting.delete(id);reject(new Error(timeoutMessage));},DETECTION_TIMEOUT_MS);
    waiting.set(id,{resolve,reject,timer});
    active.child.stdin.write(JSON.stringify({id,...request})+'\n');
  });
}

export async function robotEndpoint(port){
  if(![50091,1883].includes(port))throw new Error('连接器不支持该转发端口');
  const active=await activeWorker();
  await requestWorker(active,{action:'ready'},'SSH 认证或本体身份查询超过120秒，未提交本次指令');
  return {host:'127.0.0.1',port:active.ports[String(port)]};
}

export async function runSshOperation(action,input,signal){
  signal?.throwIfAborted();
  const active=await activeWorker();
  signal?.throwIfAborted();
  // After submission, keep waiting for the receipt even if cancelled. The
  // remote operation may already have reached the robot.
  return requestWorker(active,{action,input},'SSH 操作回执超时；结果可能未知，不自动重发。');
}

export function closeSshTransport(){
  const child=worker;worker=null;starting=null;
  if(child){child.stdin.end();const timer=setTimeout(()=>child.kill(),3000);timer.unref();}
}
process.once('exit',()=>worker?.kill());
