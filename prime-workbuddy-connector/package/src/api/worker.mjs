import {parentPort,workerData} from 'node:worker_threads';
import {z} from 'zod';
import {toolEnvironment} from '../../setup.mjs';
import {createTools} from '../tools.mjs';
import {ToolError,serializeError} from './errors.mjs';

try{
  const {model,file,saved,offline}=workerData;
  process.env.QIYUAN_ROBOT_MODEL=model.toUpperCase();
  if(!offline)Object.assign(process.env,toolEnvironment({host:saved.robot_host,serial:saved.expected_serial,
    port:saved.robot_rpc_port,settingsFile:file,cameraPort:saved.camera_local_port,model}));
  const {tools,aliases,resolve}=await createTools(model);
  const catalog=[...tools.values()].map(({name,title,description,annotations,schema})=>
    ({name,title,description,annotations,inputSchema:z.toJSONSchema(schema,{io:'input'})}));
  parentPort.postMessage({ready:true,catalog,aliases:[...aliases]});
  if(offline)parentPort.close();
  else{
    const active=new Map();
    parentPort.on('message',async message=>{
      const {id,action}=message;
      if(action==='cancel'){
        active.get(id)?.abort(new DOMException('Tool call cancelled','AbortError'));
        return;
      }
      try{
        if(action==='close'){
          // Wait for the legacy helper to exit through its existing stdin/kill cleanup.
          if(process.env.PRIME_SESSION_MODE==='legacy'){
            const legacy=await import('../q1/legacy-ssh-transport.mjs');
            legacy.closeSshTransport();
          }
          parentPort.postMessage({id,result:null});
          parentPort.close();
          return;
        }
        const tool=resolve(message.name);
        if(!tool)throw new ToolError('Unknown tool '+message.name+' for '+model.toUpperCase(),{code:'UNKNOWN_TOOL'});
        const parsed=tool.schema.safeParse(message.args);
        if(!parsed.success)throw new ToolError('Invalid tool arguments',{
          code:'INVALID_TOOL_ARGUMENTS',issues:parsed.error.issues});
        const controller=new AbortController();
        active.set(id,controller);
        const long=['qiyuan_ask_question','qiyuan_batch'].includes(tool.name);
        const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(message.timeoutMs??(long?300_000:120_000))]);
        signal.throwIfAborted();
        const result=await tool.handler(parsed.data,{signal});
        if(result?.ok===false)throw new ToolError(result.error??'Tool failed',{code:'TOOL_FAILED',result});
        parentPort.postMessage({id,result});
      }catch(error){parentPort.postMessage({id,error:serializeError(error)});}
      finally{active.delete(id);}
    });
  }
}catch(error){
  parentPort.postMessage({ready:false,error:serializeError(error)});
  parentPort.close();
}
