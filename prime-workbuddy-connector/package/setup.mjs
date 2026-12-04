import fs from 'node:fs/promises';
import {constants} from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {isIP} from 'node:net';
import {createHash,randomUUID} from 'node:crypto';
import {createServer} from 'node:net';
import {preparePython} from './src/install/prepare-runtime.mjs';
import {projectRoot as root} from './src/paths.mjs';
import {modelFromSettings,parseModel} from './src/cli/robot-model.mjs';

export async function sshSettings(options={},previous={}){
  const username=options.sshUsername??previous.robot_ssh_username??'run';
  const port=Number(options.sshPort??previous.robot_ssh_port??22);
  if(typeof username!=='string'||!username.trim()||/\s|[\x00-\x1f\x7f]/u.test(username.trim()))
    throw new Error('SSH 用户名无效。');
  if(!Number.isInteger(port)||port<1||port>65535)throw new Error('SSH 端口必须为1～65535。');
  let key=options.sshKeyFile??previous.robot_ssh_key_file??'';
  if(typeof key!=='string')throw new Error('SSH -i 字段应填写本机私钥文件路径。');
  if(/[\x00-\x1f\x7f]/u.test(key))throw new Error('SSH -i 路径不能包含控制字符。');
  key=key.trim();
  if(key.length>=2&&((key.startsWith('"')&&key.endsWith('"'))||(key.startsWith("'")&&key.endsWith("'"))))key=key.slice(1,-1);
  if(/^~[\\/]/u.test(key))key=path.join(os.homedir(),key.slice(2));
  if(key){
    if(!path.isAbsolute(key)||/^[\\/]{2}/u.test(key)||/[\x00-\x1f\x7f]/u.test(key)||/\.pub$/iu.test(key))
      throw new Error('SSH -i 请填写本机私钥的绝对路径（不是 .pub 公钥或完整 ssh 命令）。');
    try{
      key=await fs.realpath(key);
      if(/^[\\/]{2}/u.test(key)||/\.pub$/iu.test(key)||!(await fs.stat(key)).isFile())throw new Error('not a local private key file');
      await fs.access(key,constants.R_OK);
    }catch{throw new Error('SSH -i 私钥文件不存在、不是本机文件或不可读，请检查路径。');}
  }
  return {robot_ssh_username:username.trim(),robot_ssh_port:port,...(key?{robot_ssh_key_file:key}:{})};
}

export function toolEnvironment({host,port='50091',serial,settingsFile=path.join(root,'suite-settings.json'),cameraPort=8765,model='q1'}={}){
  if(typeof host!=='string'||!host.trim())throw new Error('请填写机器人 IP，不能留空。');
  host=host.trim();
  if(isIP(host)!==4)throw new Error('机器人地址须为有效 IPv4 地址。');
  if(!Number.isInteger(Number(port))||Number(port)<1||Number(port)>65535)throw new Error('RPC 端口无效。');
  if(Number(port)!==50091)throw new Error('机器人内部 RPC 端口固定为 50091');
  if(typeof serial!=='string'||!serial.trim())throw new Error('机器人序列号不能为空。');
  serial=serial.trim();
  return {QIYUAN_ROBOT_MODEL:parseModel(model).toUpperCase(),QIYUAN_TRANSPORT:'ssh',QIYUAN_ROBOT_HOST:host,QIYUAN_ROBOT_RPC_PORT:String(Number(port)),QIYUAN_EXPECTED_SERIAL:serial,
    QIYUAN_SUITE_SETTINGS:path.resolve(settingsFile),QIYUAN_CAMERA_LOCAL_PORT:String(cameraPort)};
}

async function availablePort(preferred){
  return new Promise((resolve,reject)=>{
    const server=createServer();
    server.once('error',error=>{
      if(error.code==='EADDRINUSE')resolve(availablePort(0));else reject(error);
    });
    server.listen(preferred,'127.0.0.1',()=>{const selected=server.address().port;server.close(error=>error?reject(error):resolve(selected));});
  });
}

export async function configure(options={}){
  if(Number(process.versions.node.split('.')[0])<22)throw new Error('请使用 Node.js 22 或更新版本。');
  const env=toolEnvironment(options),profile=path.resolve(options.profile||os.homedir());
  const settingsFile=path.resolve(options.settingsFile||path.join(root,'suite-settings.json'));
  let previousSettings={};
  try{previousSettings=JSON.parse((await fs.readFile(settingsFile,'utf8')).replace(/^\uFEFF/u,''));}catch(error){if(error.code!=='ENOENT')throw new Error('已有套件设置无法读取，未覆盖：'+error.message);}
  const model=parseModel(options.model??modelFromSettings(previousSettings));
  if(Object.keys(previousSettings).length&&modelFromSettings(previousSettings)!==model)throw new Error('Robot model differs from the existing settings. Use a separate settings file.');
  const sameRobot=previousSettings.expected_serial===env.QIYUAN_EXPECTED_SERIAL;
  const ssh=await sshSettings(options,sameRobot?previousSettings:{});
  if(!ssh.robot_ssh_key_file)throw new Error('请填写密钥路径');
  const stateKey=createHash('sha256').update(env.QIYUAN_ROBOT_HOST+'|'+env.QIYUAN_EXPECTED_SERIAL).digest('hex').slice(0,16);
  const stateDir=path.resolve(options.stateDirectory||(sameRobot?previousSettings.state_dir:undefined)||
    path.join(profile,'.workbuddy/local_storage',model==='t1'?'robot-suite':'q1-robot-suite',stateKey));
  const motionLockPath=options.motionLockPath||(sameRobot?previousSettings.motion_lock_path:undefined)||path.join(stateDir,'.motion-lock');
  const explicitPorts=[options.cameraPort,options.greetingPort,options.audioPort].filter(value=>value!==undefined);
  if(explicitPorts.some(value=>!Number.isInteger(value)||value<1||value>65535)||new Set(explicitPorts).size!==explicitPorts.length)
    throw new Error('本机视频、问候、音频端口必须是1～65535的不同数字。');
  const selected=new Set();
  const selectPort=async(explicit,saved,fallback)=>{
    let value=explicit??(sameRobot?saved:undefined);
    if(value!==undefined){
      if(!Number.isInteger(value)||value<1||value>65535||selected.has(value))throw new Error('已保存或指定的本机端口无效或互相冲突，请重新指定不同端口。');
    }else{
      value=await availablePort(selected.has(fallback)||explicitPorts.includes(fallback)?0:fallback);
      while(selected.has(value)||explicitPorts.includes(value))value=await availablePort(0);
    }
    selected.add(value);return value;
  };
  const portOffset=model==='t1'?100:0;
  const cameraPort=await selectPort(options.cameraPort,previousSettings.camera_local_port,8765+portOffset);
  const greetingPort=await selectPort(options.greetingPort,previousSettings.greeting_local_port,8770+portOffset);
  const audioPort=await selectPort(options.audioPort,previousSettings.audio_local_port,8772+portOffset);
  const settings={...(sameRobot?previousSettings:{}),app_id:'workbuddy-'+model+'-robot-suite',robot_model:model.toUpperCase(),transport:'ssh',robot_host:env.QIYUAN_ROBOT_HOST,
    expected_serial:env.QIYUAN_EXPECTED_SERIAL,robot_rpc_port:Number(env.QIYUAN_ROBOT_RPC_PORT),
    robot_mqtt_port:1883,robot_rtsp_port:2554,robot_audio_port:6001,...ssh,
    profile,state_dir:stateDir,motion_lock_path:motionLockPath,camera_local_port:cameraPort,
    greeting_local_port:greetingPort,audio_local_port:audioPort,motion_task_port:0,
    video_viewer_directory:path.join(root,'components/robot-live-viewer'),
    ...(sameRobot&&previousSettings.python_path?{python_path:previousSettings.python_path}:{})};
  await fs.mkdir(path.dirname(settingsFile),{recursive:true,mode:0o700});
  const settingsTemp=settingsFile+'.'+randomUUID()+'.tmp';
  let python={dependencies_ready:false,skipped:true};
  await fs.writeFile(settingsTemp,JSON.stringify(settings,null,2)+'\n',{flag:'wx',mode:0o600});
  try{
    if(options.installPython!==false)python=await preparePython({settingsFile:settingsTemp,python:options.python,runtimeDirectory:options.runtimeDirectory});
    await fs.rename(settingsTemp,settingsFile);
  }finally{await fs.unlink(settingsTemp).catch(()=>{});}
  return {ok:true,settings_file:settingsFile,python};
}
