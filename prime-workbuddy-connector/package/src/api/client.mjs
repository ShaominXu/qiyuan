import {Worker} from 'node:worker_threads';
import {findSettings} from '../cli/settings.mjs';
import {ToolError} from './errors.mjs';

const workerURL=new URL('./worker.mjs',import.meta.url);

function workerOptions(data){
  const env={...process.env};
  for(const key of Object.keys(env))if(key.startsWith('QIYUAN_'))delete env[key];
  // Host CLI/V8/test-runner flags may be invalid for workers. These modules are
  // plain ESM and need no application loaders or preloads.
  return {workerData:data,env,execArgv:[]};
}

class Connection {
  constructor(data){
    this.pending=new Map();
    this.sequence=0;
    this.offline=data.offline;
    this.worker=new Worker(workerURL,workerOptions(data));
    this.ready=new Promise((resolve,reject)=>{
      this.worker.on('message',message=>{
        if(message.ready!==undefined){
          if(message.error){this.failure=new ToolError(message.error.message,message.error);reject(this.failure);}
          else resolve(message);
        }else{
          const pending=this.pending.get(message.id);
          if(!pending)return;
          this.pending.delete(message.id);
          pending.cleanup();
          if(message.error)pending.reject(new ToolError(message.error.message,message.error));
          else pending.resolve(message.result);
        }
        if(!this.pending.size&&!this.offline&&!this.closing)this.worker.unref();
      });
      const fail=error=>{
        this.failure=error;
        reject(error);
        for(const pending of this.pending.values()){
          pending.cleanup();pending.reject(error);
        }
        this.pending.clear();
      };
      this.worker.on('error',error=>fail(new ToolError(error.message,{code:'WORKER_ERROR'})));
      this.exited=new Promise(done=>this.worker.once('exit',code=>{
        fail(this.failure??new ToolError('Tool worker exited ('+code+'); submitted operations are not retried',{
          code:'WORKER_EXITED'}));
        done();
      }));
    });
  }

  async request(message,signal){
    signal?.throwIfAborted();
    await this.ready;
    signal?.throwIfAborted();
    if(this.failure)throw this.failure;
    if(message.action==='close')this.closing=true;
    const id=++this.sequence;
    return new Promise((resolve,reject)=>{
      const cancel=()=>this.worker.postMessage({id,action:'cancel'});
      const cleanup=()=>signal?.removeEventListener('abort',cancel);
      this.pending.set(id,{resolve,reject,cleanup});
      this.worker.ref();
      try{
        this.worker.postMessage({id,...message});
        signal?.addEventListener('abort',cancel,{once:true});
      }catch(error){
        this.pending.delete(id);cleanup();
        if(!this.pending.size)this.worker.unref();
        reject(error);
      }
    });
  }
}

/** Create functions for every tool and alias of the selected robot model. */
export async function createClient(options={}){
  const {file,saved,model}=await findSettings(options);
  // Existing handlers capture configuration at import time. Separate workers
  // keep clients and the host application's environment independent.
  const metadata=new Connection({model,offline:true});
  const {catalog,aliases}=await metadata.ready;
  await metadata.exited;
  const entries=new Map(catalog.map(tool=>[tool.name,tool]));
  const names=new Map(aliases);
  const resolve=name=>entries.get(names.get(name)??name);
  let connection,closing,closed=false;
  const calls=new Set();
  const client={
    model,
    settings:file,
    listTools(){return structuredClone(catalog.map(({inputSchema,...tool})=>tool));},
    describeTool(name){
      const tool=resolve(name);
      if(!tool)throw new ToolError('Unknown tool '+name+' for '+model.toUpperCase(),{code:'UNKNOWN_TOOL'});
      return structuredClone(tool);
    },
    callTool(name,args={},callOptions={}){
      const run=async()=>{
        if(closed)throw new ToolError('Client is closed',{code:'CLIENT_CLOSED'});
        if(!resolve(name))throw new ToolError('Unknown tool '+name+' for '+model.toUpperCase(),{code:'UNKNOWN_TOOL'});
        const {signal,timeoutMs}=callOptions;
        signal?.throwIfAborted();
        if(timeoutMs!==undefined&&(!Number.isInteger(timeoutMs)||timeoutMs<1||timeoutMs>2**31-1))
          throw new TypeError('timeoutMs must be an integer between 1 and 2147483647');
        if(!saved)throw new ToolError('Settings not found at '+file+'. Run prime-cli setup.',{code:'SETTINGS_NOT_FOUND'});
        connection??=new Connection({model,file,saved});
        return connection.request({action:'call',name,args,timeoutMs},signal);
      };
      const pending=run();
      calls.add(pending);
      pending.then(()=>calls.delete(pending),()=>calls.delete(pending));
      return pending;
    },
    close(){
      if(!closing){
        closed=true;
        closing=(async()=>{
          await Promise.allSettled([...calls]);
          if(connection){
            try{await connection.request({action:'close'});}
            finally{await connection.exited;}
          }
        })();
      }
      return closing;
    },
  };
  client.tools=Object.freeze(Object.fromEntries([...entries.keys(),...names.keys()]
    .map(name=>[name,(args,options)=>client.callTool(name,args,options)])));
  // Keep the ergonomic function layer available directly on the client too:
  // `robot.qiyuan_speak_text(args)` is equivalent to `robot.tools.qiyuan_speak_text(args)`.
  for(const [name,fn] of Object.entries(client.tools)){
    if(!(name in client))client[name]=fn;
  }
  return Object.freeze(client);
}
