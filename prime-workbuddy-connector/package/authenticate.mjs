import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {parseArgs} from 'node:util';
import {spawn} from 'node:child_process';
import {pythonEnvironment} from './src/install/prepare-runtime.mjs';
const root=path.dirname(fileURLToPath(import.meta.url));
try{
  const {values}=parseArgs({options:{'key-file':{type:'string',short:'i'},username:{type:'string'},
    port:{type:'string'},'separate-passphrase':{type:'boolean',default:false},password:{type:'boolean',default:false},
    auto:{type:'boolean'},status:{type:'boolean',default:false}}});
  if(values.password)throw new Error('本包要求 SSH 私钥；请使用 --key-file。');
  const file=process.env.QIYUAN_SUITE_SETTINGS||path.join(root,'suite-settings.json');
  const settings=JSON.parse((await fs.readFile(file,'utf8')).replace(/^\uFEFF/u,''));
  if(!settings.robot_host||!settings.expected_serial||!settings.python_path)throw new Error('请先运行 prime-cli setup。');
  const status=await new Promise((resolve,reject)=>{
    const child=spawn(settings.python_path,['-B','-X','utf8',path.join(root,'components/credentials.py'),values.status?'status':values.auto?'auto':'setup','--service-dir',root,
      ...(values['key-file']!==undefined?['--key-file',values['key-file']]:[]),
      ...(values.username!==undefined?['--username',values.username]:[]),
      ...(values.port!==undefined?['--port',values.port]:[]),
      ...(values['separate-passphrase']?['--separate-passphrase']:[])],{cwd:root,stdio:'inherit',shell:false,windowsHide:true,
      env:{...pythonEnvironment(root),QIYUAN_SUITE_SETTINGS:file,QIYUAN_ROBOT_HOST:settings.robot_host,QIYUAN_EXPECTED_SERIAL:settings.expected_serial,PYTHONUTF8:'1'}});
    child.once('error',reject);child.once('exit',resolve);
  });
  if(status!==0)throw new Error('认证未完成。未自动重试。');
  if(!values.status&&!values.auto)console.log('SSH 认证已保存。现在可用 prime-cli check 检查连接。');
}catch(error){console.error(error.message);process.exitCode=1;}
