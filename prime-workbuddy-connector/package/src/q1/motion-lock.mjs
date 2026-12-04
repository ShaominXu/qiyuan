import {open,unlink,mkdir,readFile} from 'node:fs/promises';
import path from 'node:path';
import {projectRoot} from '../paths.mjs';

export async function withMotionLock(action){
  const file=process.env.QIYUAN_SUITE_SETTINGS;
  const settings=file?JSON.parse((await readFile(file,'utf8')).replace(/^\uFEFF/u,'')):{};
  const lockPath=path.resolve(settings.motion_lock_path||path.join(settings.state_dir||path.join(projectRoot,'state'),'.motion-lock'));
  let lock;
  try{
    await mkdir(path.dirname(lockPath),{recursive:true});
    lock=await open(lockPath,'wx');
    await lock.writeFile(JSON.stringify({pid:process.pid,started:new Date().toISOString()}));
  }catch(error){
    if(lock){await lock.close();await unlink(lockPath);}
    if(error.code==='EEXIST')throw new Error('另一个机器人动作正在执行，或之前的进程异常退出。请先查询状态，勿并发下发动作。');
    throw error;
  }
  try{return await action();}
  finally{await lock.close();await unlink(lockPath);}
}
