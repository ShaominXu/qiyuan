import {runSshOperation} from '../../q1/ssh-transport.mjs';

// Native task owns body/camera timing. A submitted failure must never fall back.
async function invoke(operation,args,signal){
  if(signal?.aborted)throw new Error('任务已取消，未发送原生变形。');
  const result=await runSshOperation('native_transform',{operation,...args},signal);
  if(result.ok!==true){
    const error=new Error(result.error||'原生变形结果未知；不补发身体或摄像头指令。');
    error.sequence_result=result;
    throw error;
  }
  return result;
}
export const nativeTransform={
  check:(args,signal)=>invoke('check',args,signal),
  run:(args,signal)=>invoke('run',args,signal)
};
