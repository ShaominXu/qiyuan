import fs from 'node:fs/promises';
import {constants} from 'node:fs';
import path from 'node:path';
import {spawn,spawnSync} from 'node:child_process';
import {createHash,randomUUID} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {parseArgs} from 'node:util';
import {DETECTION_TIMEOUT_MS,UV_HTTP_TIMEOUT_SECONDS,DOWNLOAD_STEP_TIMEOUT_MS} from './install-timeouts.mjs';
import {projectRoot as root} from '../paths.mjs';
export const PYTHON_PACKAGE_INDEX='https://pypi.tuna.tsinghua.edu.cn/simple';

export function pythonEnvironment(base=root,source=process.env,runtimeDirectory=path.join(base,'.runtime')){
  const env={...source};
  for(const key of Object.keys(env)){
    if(/^(UV_|PIP_|PYTHON)/i.test(key)||/^(VIRTUAL_ENV|CONDA_PREFIX|CONDA_DEFAULT_ENV|__PYVENV_LAUNCHER__|MACOSX_DEPLOYMENT_TARGET)$/i.test(key))delete env[key];
  }
  return {...env,PYTHONUTF8:'1',PYTHONNOUSERSITE:'1',PYTHONDONTWRITEBYTECODE:'1',
    OPENBLAS_NUM_THREADS:'1',OMP_NUM_THREADS:'1',UV_NO_CONFIG:'1',UV_NO_PROGRESS:'1',UV_HTTP_TIMEOUT:String(UV_HTTP_TIMEOUT_SECONDS),
    UV_DEFAULT_INDEX:PYTHON_PACKAGE_INDEX,
    UV_PYTHON_INSTALL_DIR:path.join(runtimeDirectory,'managed-python'),
    UV_CACHE_DIR:path.join(runtimeDirectory,'uv-cache'),...(process.platform==='darwin'?{MACOSX_DEPLOYMENT_TARGET:'14.0'}:{})};
}

export function platformKey(platform=process.platform,arch=process.arch,macVersion){
  if(platform==='win32'&&arch==='x64')return 'windows-x64';
  if(platform==='darwin'&&['arm64','x64'].includes(arch)){
    if(!/^\d+\./u.test(macVersion||'')||Number(macVersion.split('.')[0])<14)throw new Error('当前音视频依赖要求 macOS 14 或更新版本。');
    return 'macos-'+arch;
  }
  throw new Error('当前安装包支持 Windows x64、macOS Apple Silicon 和 Intel；不支持当前系统或架构。');
}

function inside(base,file){
  const relative=path.relative(path.resolve(base),path.resolve(file));
  return relative!==''&&!relative.startsWith('..'+path.sep)&&relative!=='..'&&!path.isAbsolute(relative);
}
const digest=data=>createHash('sha256').update(data).digest('hex');
async function readJson(file){return JSON.parse((await fs.readFile(file,'utf8')).replace(/^\uFEFF/u,''));}
async function writeJson(file,value){
  const temporary=file+'.'+randomUUID()+'.tmp';
  try{await fs.writeFile(temporary,JSON.stringify(value,null,2)+'\n',{mode:0o600,flag:'wx'});await fs.rename(temporary,file);}
  finally{await fs.unlink(temporary).catch(()=>{});}
}

export async function verifiedUv(base,policy,key){
  const item=policy.platforms?.[key];
  if(!item||!/^\d+\.\d+\.\d+$/u.test(policy.uv_version)||!/^3\.12\.\d+$/u.test(policy.python_version))throw new Error('运行时版本策略无效，请重新解压完整安装包。');
  const file=path.resolve(base,item.uv_path);
  if(!inside(path.join(base,'bootstrap/uv'),file))throw new Error('uv 路径超出安装包。');
  if((await fs.lstat(file)).isSymbolicLink()||digest(await fs.readFile(file))!==item.uv_sha256)throw new Error('uv 文件校验失败，请重新下载完整安装包。');
  if(process.platform!=='win32'){
    try{await fs.access(file,constants.X_OK);}
    catch(error){
      if(error.code!=='EACCES')throw error;
      await fs.chmod(file,0o755);
    }
  }
  const probe=spawnSync(file,['--version'],{env:pythonEnvironment(base),encoding:'utf8',windowsHide:true,timeout:DETECTION_TIMEOUT_MS});
  if(probe.status!==0||!probe.stdout.startsWith('uv '+policy.uv_version+' '))throw new Error('无法启动随包 uv，请确认当前系统、架构和文件权限。');
  return file;
}

async function command(executable,args,base,runtimeDirectory){
  await new Promise((resolve,reject)=>{
    let tail='',settled=false;
    const child=spawn(executable,args,{cwd:base,shell:false,windowsHide:true,stdio:['ignore','inherit','pipe'],env:pythonEnvironment(base,process.env,runtimeDirectory)});
    const timer=setTimeout(()=>{child.kill();finish(new Error('环境准备超过 10 分钟，请检查网络后重试；原环境未切换。'));},DOWNLOAD_STEP_TIMEOUT_MS);
    const finish=error=>{if(settled)return;settled=true;clearTimeout(timer);error?reject(error):resolve();};
    child.stderr.setEncoding('utf8');
    child.stderr.on('data',chunk=>{tail=(tail+chunk).slice(-3000);process.stderr.write(chunk);});
    child.once('error',finish);
    child.once('close',code=>finish(code===0?null:new Error('uv 环境准备失败，可重新运行安装入口继续使用下载缓存。\n'+tail.trim())));
  });
}

async function acquireLock(directory){
  const file=path.join(directory,'prepare.lock');
  for(let attempt=0;attempt<2;attempt++){
    try{
      const handle=await fs.open(file,'wx',0o600);
      await handle.writeFile(JSON.stringify({pid:process.pid,created_at:new Date().toISOString()}));
      return async()=>{await handle.close();await fs.unlink(file).catch(()=>{});};
    }catch(error){
      if(error.code!=='EEXIST')throw error;
      let previous;try{previous=await readJson(file);}catch{throw new Error('安装锁无法读取，请关闭其他安装窗口后检查 .runtime/prepare.lock。');}
      if(!Number.isInteger(previous.pid)||previous.pid<=0)throw new Error('安装锁无效，请检查 .runtime/prepare.lock。');
      let alive=true;try{process.kill(previous.pid,0);}catch(error){if(error.code==='ESRCH')alive=false;}
      if(alive)throw new Error('另一个安装程序正在准备环境，请等待该窗口完成。');
      await fs.unlink(file);
    }
  }
  throw new Error('无法取得安装锁，请稍后重试。');
}

function health(executable,base,policy,expected,runtimeDirectory){
  return spawnSync(executable,['-I','-B','-X','utf8','-c',
    'import sys,json,platform;from importlib.metadata import version;assert sys.version.split()[0]==sys.argv[1];assert sys.implementation.name=="cpython";assert sys.prefix!=sys.base_prefix;assert all(version(name)==wanted for name,wanted in json.loads(sys.argv[2]).items());import av,cv2,PIL,paramiko,numpy,pyvirtualcam;print(json.dumps({"version":sys.version.split()[0],"base_prefix":sys.base_prefix,"machine":platform.machine()}))',
    policy.python_version,JSON.stringify(expected)],{env:pythonEnvironment(base,process.env,runtimeDirectory),encoding:'utf8',timeout:DETECTION_TIMEOUT_MS,windowsHide:true});
}

export async function preparePython({settingsFile=path.join(root,'suite-settings.json'),python,baseDirectory=root,runtimeDirectory}={}){
  const base=await fs.realpath(baseDirectory),settings=await readJson(settingsFile);
  if(python)throw new Error('本版由 uv 管理固定 Python，不再使用 --python 指定系统解释器。请移除该参数后重试。');
  const macVersion=process.platform==='darwin'?spawnSync('/usr/bin/sw_vers',['-productVersion'],{encoding:'utf8',timeout:DETECTION_TIMEOUT_MS}).stdout.trim():undefined;
  const key=platformKey(process.platform,process.arch,macVersion),policy=await readJson(path.join(base,'runtime-policy.json'));
  const uv=await verifiedUv(base,policy,key),runtime=path.resolve(runtimeDirectory||path.join(base,'.runtime'));
  await fs.mkdir(runtime,{recursive:true});
  const unlock=await acquireLock(runtime);
  try{
    const requirements=path.join(base,'requirements',key+'.txt'),bytes=await fs.readFile(requirements);
    const lines=bytes.toString('utf8').split(/\r?\n/u).map(line=>line.trim()).filter(line=>line&&!line.startsWith('#'));
    if(!lines.length||lines.some(line=>!/^[-\w.]+==[\w.]+$/u.test(line)))throw new Error('依赖锁文件格式无效；仅允许完整固定版本。');
    const expected=Object.fromEntries(lines.map(line=>line.split('=='))),fingerprint=digest(bytes);
    const marker=path.join(runtime,'active-python.json');
    let active;try{active=await readJson(marker);}catch(error){if(error.code!=='ENOENT'&&!(error instanceof SyntaxError))throw error;}
    let executable,reused=false;
    if((active?.runtime_directory===runtime||active?.package_directory===base)&&active?.python_version===policy.python_version&&active?.requirements_sha256===fingerprint&&active?.platform===key&&
       typeof active.python_path==='string'&&inside(path.join(runtime,'envs'),active.python_path)){
      const result=health(active.python_path,base,policy,expected,runtime);
      if(result.status===0&&inside(path.join(runtime,'managed-python'),JSON.parse(result.stdout).base_prefix)){executable=active.python_path;reused=true;}
    }
    if(!executable){
      console.log('正在通过 uv 准备独立 Python '+policy.python_version+'，首次需要联网…');
      await command(uv,['python','install',policy.python_version,'--no-bin','--no-registry','--no-config'],base,runtime);
      const environment=path.join(runtime,'envs','py-'+randomUUID().slice(0,8));
      await command(uv,['venv',environment,'--python',policy.python_version,'--managed-python','--no-python-downloads','--no-project','--no-config'],base,runtime);
      executable=path.join(environment,process.platform==='win32'?'Scripts/python.exe':'bin/python');
      console.log('正在安装锁定版本的音视频和 SSH 依赖…');
      await command(uv,['pip','sync','--python',executable,'--only-binary',':all:','--default-index',PYTHON_PACKAGE_INDEX,'--no-config',requirements],base,runtime);
      const result=health(executable,base,policy,expected,runtime);
      if(result.status!==0)throw new Error('新环境健康检查失败，未切换原环境：'+(result.error?.message||result.stderr||'库导入失败').trim().slice(-1500));
      if(!inside(path.join(runtime,'managed-python'),JSON.parse(result.stdout).base_prefix))throw new Error('解释器不是本套件的 uv 托管版本，未切换原环境。');
      await command(uv,['pip','check','--python',executable,'--no-config'],base,runtime);
      active={schema:1,package_directory:base,runtime_directory:runtime,python_version:policy.python_version,python_path:executable,
        platform:key,requirements_sha256:fingerprint,uv_version:policy.uv_version,created_at:new Date().toISOString()};
      await writeJson(marker,active);
    }
    settings.python_path=executable;settings.python_environment=path.dirname(path.dirname(executable));
    settings.python_version=policy.python_version;settings.python_manager='uv';settings.uv_version=policy.uv_version;
    settings.python_package_index=PYTHON_PACKAGE_INDEX;
    await writeJson(settingsFile,settings);
    return {ok:true,python_path:executable,python_version:policy.python_version,python_manager:'uv',uv_version:policy.uv_version,
      reused,dependencies_ready:true,python_package_index:PYTHON_PACKAGE_INDEX,detection_timeout_seconds:DETECTION_TIMEOUT_MS/1000,uv_http_timeout_seconds:UV_HTTP_TIMEOUT_SECONDS,
      platform:process.platform,architecture:process.arch,requirements_file:requirements,
      system_python_used:false,robot_control_requests_sent:0,speech_requests_sent:0};
  }finally{await unlock();}
}
if(process.argv[1]&&pathToFileURL(path.resolve(process.argv[1])).href===import.meta.url){
  try{
    const {values}=parseArgs({options:{'settings-file':{type:'string'}}});
    console.log(JSON.stringify(await preparePython({settingsFile:values['settings-file']}),null,2));
  }catch(error){console.error(error.message);process.exitCode=1;}
}
