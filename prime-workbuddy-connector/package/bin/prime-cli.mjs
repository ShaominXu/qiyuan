#!/usr/bin/env node
import {randomUUID} from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {spawn,spawnSync} from 'node:child_process';
import {parseArgs} from 'node:util';
import {fileURLToPath} from 'node:url';
import {z} from 'zod';
import {configure,toolEnvironment} from '../setup.mjs';
import {installSkills} from '../src/install/skill-install.mjs';
import {parseModel} from '../src/cli/robot-model.mjs';
import {configDirectory,defaultSettings,modelFile,t1Settings,findSettings} from '../src/cli/settings.mjs';
import {promptSetup} from '../src/cli/prompt-setup.mjs';
import {pythonEnvironment} from '../src/install/prepare-runtime.mjs';
import {createTools} from '../src/tools.mjs';
import {projectRoot} from '../src/paths.mjs';

const {version}=JSON.parse(await fs.readFile(new URL('../package.json',import.meta.url),'utf8'));
const home=os.homedir();
const settings={type:'string'};
const modelOptions={settings,model:{type:'string'}};
const options={
  setup:{...modelOptions,host:{type:'string'},serial:{type:'string'},'ssh-key-file':{type:'string',short:'i'},
    'ssh-user':{type:'string'},'ssh-port':{type:'string'}},
  auth:{...modelOptions,auto:{type:'boolean'},status:{type:'boolean'},'separate-passphrase':{type:'boolean'}},
  check:modelOptions,
  'listen-voice':modelOptions,
  'cleanup-voice':modelOptions,
  set:{},
  session:modelOptions,
  'install-skill':{profile:{type:'string'}},
  list:modelOptions,
  describe:modelOptions,
};

const help=`prime-cli ${version}

  prime-cli session start|status|stop|request-status ID [--model q1|t1]
  prime-cli set q1|t1|auto
  prime-cli list [--model q1|t1] [--settings PATH]
  prime-cli describe TOOL [--model q1|t1] [--settings PATH]
  prime-cli TOOL [--args JSON | --args-file PATH | --args-file -] [--settings PATH]
  prime-cli qiyuan_speak_text --args '{"text":"你好"}' [--no-gestures]
  prime-cli setup [--model q1|t1] [--host IP] [--serial SN] [--ssh-key-file PATH] [--ssh-user USER] [--ssh-port PORT] [--settings PATH]
  prime-cli auth [--auto | --status | --separate-passphrase] [--settings PATH]
  prime-cli check [--settings PATH]
  prime-cli batch [--args JSON | --args-file PATH] [--model q1|t1]
  prime-cli listen-voice [--model q1|t1] [--settings PATH]
  prime-cli cleanup-voice [--model q1] [--settings PATH]
  prime-cli install-skill [--profile PATH]

Q1 settings default to ${defaultSettings}; T1 settings default to ${t1Settings}.
Set selects a default model without contacting the robot. Use set auto to detect it from saved settings.
Use --settings or QIYUAN_SUITE_SETTINGS to select an existing settings file.
List and describe work offline. Check verifies robot identity through SSH.
Tool calls write a JSON receipt to stdout. Failed calls exit with status 1.
Listen-voice streams final speech transcripts as JSON lines until interrupted.`;

const print=value=>console.log(JSON.stringify(value,null,2));

async function setModel(value){
  const model=value==='auto'?value:parseModel(value);
  await fs.mkdir(configDirectory,{recursive:true,mode:0o700});
  const temp=modelFile+'.'+randomUUID()+'.tmp';
  try{
    await fs.writeFile(temp,JSON.stringify({model})+'\n',{flag:'wx',mode:0o600});
    await fs.rename(temp,modelFile);
  }finally{await fs.unlink(temp).catch(()=>{});}
  print({ok:true,model});
}

async function setup(values){
  const {file,saved,model}=await findSettings(values);
  const interactive=process.stdin.isTTY&&process.stdout.isTTY;
  if(interactive&&[values.host,values.serial,values['ssh-key-file']].some(value=>value===undefined)){
    values=await promptSetup(file,values,saved,model);
    if(!values)return;
  }
  await configure({host:values.host??saved?.robot_host,serial:values.serial??saved?.expected_serial,
    sshKeyFile:values['ssh-key-file'],sshUsername:values['ssh-user'],sshPort:values['ssh-port'],
    model,settingsFile:file,runtimeDirectory:path.join(configDirectory,'runtime')});
  return authenticate(file,{auto:true},model);
}

function authenticate(file,values,model){
  if(!values.status&&!values.auto&&(!process.stdin.isTTY||!process.stdout.isTTY)){
    throw new Error('Use prime-cli auth --auto for automatic authentication; enter private-key passphrases in an interactive terminal.');
  }
  const script=fileURLToPath(new URL('../authenticate.mjs',import.meta.url));
  const flag=values.status?'--status':values.auto?'--auto':values['separate-passphrase']?'--separate-passphrase':null;
  const result=spawnSync(process.execPath,[script,...(flag?[flag]:[])],{
    stdio:values.auto?['ignore','inherit','inherit']:'inherit',env:{...process.env,QIYUAN_ROBOT_MODEL:model.toUpperCase(),QIYUAN_SUITE_SETTINGS:file},
  });
  if(result.error)throw result.error;
  process.exitCode=result.status??1;
}

async function toolArgs(values){
  if(values.args!==undefined&&values['args-file']!==undefined)throw new Error('Use either --args or --args-file.');
  const file=values['args-file'];
  if(file==='-'){
    const chunks=[];
    for await(const chunk of process.stdin)chunks.push(chunk);
    return JSON.parse(Buffer.concat(chunks).toString('utf8').replace(/^\uFEFF/u,''));
  }
  return JSON.parse((file===undefined?values.args??'{}':await fs.readFile(file,'utf8')).replace(/^\uFEFF/u,''));
}

async function callTool(tool,args){
  const {closeSshTransport}=await import('../src/q1/ssh-transport.mjs');
  const question=['qiyuan_ask_question','qiyuan_q1_ask_question','qiyuan_q1_batch','qiyuan_batch'].includes(tool.name);
  const cancellable=question||tool.name.endsWith('_speak_text');
  const controller=new AbortController();
  const cancel=()=>controller.abort(new Error('语音操作已取消。'));
  if(cancellable){
    process.on('SIGINT',cancel);
    process.on('SIGTERM',cancel);
  }
  try{
    const deadline=AbortSignal.timeout(question?300_000:120_000);
    const signal=cancellable?AbortSignal.any([deadline,controller.signal]):deadline;
    const result=await tool.handler(args,{signal});
    const ok=result.ok!==false;
    if(!ok)process.exitCode=1;
    print(ok?{ok,result}:{ok,error:result.error??'Tool failed',result});
  }finally{
    if(cancellable){
      process.off('SIGINT',cancel);
      process.off('SIGTERM',cancel);
    }
    closeSshTransport();
  }
}

async function listenVoice(saved){
  try{
    if(!saved.python_path||saved.transport!=='ssh')throw new Error('Run prime-cli setup to configure SSH.');
    const child=spawn(saved.python_path,['-B','-X','utf8',path.join(projectRoot,'components','listen_voice.py')],{
      env:pythonEnvironment(projectRoot),stdio:['ignore','inherit','inherit'],windowsHide:true,
    });
    const stop=()=>child.kill();
    process.on('SIGINT',stop);
    process.on('SIGTERM',stop);
    try{
      process.exitCode=await new Promise((resolve,reject)=>{
        child.once('error',reject);
        child.once('close',code=>resolve(code??(child.killed?0:1)));
      });
    }finally{
      process.off('SIGINT',stop);
      process.off('SIGTERM',stop);
    }
  }catch(error){
    console.error(error.message);
    process.exitCode=1;
  }
}

async function main(){
  const [command,...args]=process.argv.slice(2);
  if(!command||['--help','-h'].includes(command)){console.log(help);return;}
  if(['--version','-v'].includes(command)){console.log(version);return;}
  const direct=command==='batch'||command.startsWith('qiyuan_');
  if(!direct&&!Object.hasOwn(options,command))throw new Error('Unknown command '+command+'. See prime-cli --help.');
  const {values,positionals}=parseArgs({args,allowPositionals:['describe','set','session'].includes(command),
    options:{...(direct?{...modelOptions,args:{type:'string'},'args-file':{type:'string'},'no-gestures':{type:'boolean'}}:options[command]),
      help:{type:'boolean',short:'h'}}});
  if(values.help&&!direct){console.log(help);return;}
  if(command==='describe'&&positionals.length!==1)throw new Error('Usage: prime-cli describe TOOL');
  if(command==='set'){
    if(positionals.length!==1)throw new Error('Usage: prime-cli set q1|t1|auto');
    return setModel(positionals[0]);
  }
  if(command==='setup')return setup(values);
  if(command==='install-skill')return print(await installSkills(values.profile??home));

  const offline=command==='list'||command==='describe'||values.help;
  const {file,saved,model}=await findSettings(values);
  if(!offline&&!saved)throw new Error('Settings not found at '+file+'. Run prime-cli setup.');
  if(command==='auth')return authenticate(file,values,model);
  if(command==='session'){
    const [action,identifier]=positionals;
    if(!['start','status','stop','request-status'].includes(action)||positionals.length!==(action==='request-status'?2:1))throw new Error('Usage: prime-cli session start|status|stop|request-status ID');
    process.env.QIYUAN_SUITE_SETTINGS=file;
    const {manageSession}=await import('../src/session/client.mjs');
    return print({ok:true,...await manageSession(action,identifier)});
  }

  const toolName=command==='describe'?positionals[0]:direct?command:undefined;
  if(offline){
    process.env.QIYUAN_ROBOT_MODEL=model.toUpperCase();
    delete process.env.QIYUAN_SUITE_SETTINGS;
  }else{
    Object.assign(process.env,toolEnvironment({host:saved.robot_host,serial:saved.expected_serial,
      port:saved.robot_rpc_port,settingsFile:file,cameraPort:saved.camera_local_port,model}));
  }

  if(command==='listen-voice')return listenVoice(saved);
  if(command==='cleanup-voice'){
    if(model!=='q1')throw new Error('cleanup-voice 只适用于 Q1。');
    const {microphoneAsr}=await import('../src/q1/microphone-asr.mjs');
    return print({ok:true,...await microphoneAsr(saved.python_path,'cleanup',AbortSignal.timeout(65000))});
  }

  const {tools,resolve}=await createTools(model);
  if(command==='list'){
    return print([...tools.values()].map(({name,title,description,annotations})=>({name,title,description,annotations})));
  }
  const name=command==='check'?'qiyuan_get_robot_state':toolName;
  const tool=resolve(name);
  if(!tool)throw new Error('Unknown tool '+name+' for the selected robot '+model.toUpperCase()+'. See prime-cli list.');
  if(offline){
    const {name,title,description,annotations,schema}=tool;
    return print({name,title,description,annotations,inputSchema:z.toJSONSchema(schema,{io:'input'})});
  }
  const input=await toolArgs(values);
  if(values['no-gestures']){
    if(!tool.name.endsWith('_speak_text')&&!tool.name.endsWith('_ask_question'))
      throw new Error('--no-gestures 仅用于 speak_text 或 ask_question；批次请在各项 args 中设置 gestures=false。');
    if(input&&typeof input==='object'&&!Array.isArray(input))input.gestures=false;
  }
  const parsed=tool.schema.safeParse(input);
  if(!parsed.success){
    print({ok:false,error:'Invalid tool arguments',issues:parsed.error.issues});
    process.exitCode=1;
    return;
  }
  return callTool(tool,parsed.data);
}

try{await main();}
catch(error){
  if(process.argv[2]==='listen-voice')console.error(error.message);
  else print({ok:false,error:error.message});
  process.exitCode=1;
}
