import {execFile,spawn} from 'node:child_process';
import path from 'node:path';
import {createInterface} from 'node:readline';
import {promisify} from 'node:util';
import {pythonEnvironment} from '../install/prepare-runtime.mjs';
import {projectRoot} from '../paths.mjs';

const run=promisify(execFile);

export async function microphoneAsr(python,action,signal,seconds=0){
  let stdout;
  try{
    ({stdout}=await run(python,['-B','-X','utf8',path.join(projectRoot,'components','capture_q1_voice.py'),action,String(seconds)],{
      env:pythonEnvironment(projectRoot),maxBuffer:1024*1024,
      timeout:(seconds+65)*1000,signal,windowsHide:true,
    }));
  }catch(error){
    signal?.throwIfAborted();
    throw new Error(error.stderr?.trim()||'Q1 ESR 调用失败。');
  }
  const result=JSON.parse(stdout.trim().split('\n').at(-1));
  if(result.ok===false)throw new Error(result.error);
  return result;
}

export async function microphoneSession(python,seconds,signal,onReady){
  const child=spawn(python,['-B','-X','utf8',path.join(projectRoot,'components','capture_q1_voice.py'),'session',String(seconds)],{
    env:pythonEnvironment(projectRoot),stdio:['pipe','pipe','pipe'],signal,windowsHide:true,
  });
  let failure,diagnostics='',size=0;
  child.on('error',error=>{failure=error;});
  child.stdin.on('error',error=>{failure=error;});
  child.stderr.setEncoding('utf8').on('data',chunk=>{diagnostics=(diagnostics+chunk).slice(-2000);});
  child.stdout.on('data',chunk=>{
    size+=chunk.length;
    if(size>1024*1024){
      failure=new Error('Q1 ESR 回执过大。');
      child.kill();
    }
  });
  const closed=new Promise(resolve=>child.once('close',resolve));
  const lines=createInterface({input:child.stdout,crlfDelay:Infinity});
  const events=lines[Symbol.asyncIterator]();
  const startup=setTimeout(()=>child.kill(),65000);
  try{
    const ready=await events.next();
    clearTimeout(startup);
    if(ready.done){
      await closed;
      signal?.throwIfAborted();
      throw failure??new Error(diagnostics.trim()||'Q1 ESR 节点启动失败。');
    }
    await onReady(JSON.parse(ready.value));
    signal?.throwIfAborted();
    child.stdin.end('start\n');
    const result=await events.next();
    const code=await closed;
    signal?.throwIfAborted();
    if(code!==0||result.done||failure)
      throw failure??new Error(diagnostics.trim()||'Q1 ESR 未返回结果。');
    const parsed=JSON.parse(result.value);
    if(parsed.ok===false)throw new Error(parsed.error);
    return parsed;
  }finally{
    clearTimeout(startup);
    lines.close();
    if(child.exitCode===null&&child.signalCode===null)child.kill();
    await closed;
  }
}
