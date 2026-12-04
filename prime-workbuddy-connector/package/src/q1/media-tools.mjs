import fs from 'node:fs/promises';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {z} from 'zod';
import {host,port,expectedSerial} from './robot-rpc.mjs';
import {pythonEnvironment} from '../install/prepare-runtime.mjs';
import {projectRoot as root} from '../paths.mjs';
import {sessionOperation} from '../session/client.mjs';
const scripts={video:'components/video_control.py',audio:'components/robot-play-audio/audio_control.py',
  native:'components/q1_native.py',screen:'components/robot-screen/screen_control.py',
  greeting:'components/robot-face-greeting/scripts/control.py',
  virtual:'components/robot-live-streaming/virtual_camera.py',auth:'components/credentials.py',
  capture:'components/audio_capture.py'};
const readOnlyNames=new Set(['screen_check','audio_check','audio_status','video_status',
  'auto_greeting_status','check_auto_greeting','greeting_preview','virtual_camera_status','media_auth_status',
  'audio_capture_check','audio_capture_status']);
export async function runComponent(component,args=[],{input,signal,spawnProcess=spawn}={}){
  if(component==='native'&&process.env.PRIME_SESSION_MODE!=='legacy')
    return sessionOperation('native',{kind:args[0],args:input??{}},signal);
  if(!Object.hasOwn(scripts,component))throw new Error('未知本机组件。');
  if(signal?.aborted)throw new Error('操作已取消，未启动组件。');
  const settingsFile=process.env.QIYUAN_SUITE_SETTINGS||path.join(root,'suite-settings.json');
  let settings;
  try{settings=JSON.parse((await fs.readFile(settingsFile,'utf8')).replace(/^\uFEFF/u,''));}catch{throw new Error('请先运行 prime-cli setup 完成套件配置。');}
  if(settings.robot_host!==host||settings.expected_serial!==expectedSerial||Number(settings.robot_rpc_port)!==port)throw new Error('本机组件的 IP/SN/RPC 端口与 CLI 不一致，请重新配置。');
  if(typeof settings.python_path!=='string'||!path.isAbsolute(settings.python_path))throw new Error('Python 运行环境未准备，请重新运行 prime-cli setup。');
  if(signal?.aborted)throw new Error('操作已取消，未启动组件。');
  return new Promise((resolve,reject)=>{
    const env={...pythonEnvironment(root),QIYUAN_SUITE_SETTINGS:settingsFile};
    const child=spawnProcess(settings.python_path,['-B','-X','utf8',path.join(root,scripts[component]),...args],
      {cwd:root,shell:false,windowsHide:true,stdio:['pipe','pipe','pipe'],env});
    let stdout='',stderr='',done=false;
    const finish=(error,value)=>{if(done)return;done=true;clearTimeout(timer);error?reject(error):resolve(value);};
    const timer=setTimeout(()=>{
      child.kill();finish(new Error('本机组件响应超时，结果未知；先查询对应状态，不自动重复操作。'));
    },120000);
    child.stdout.setEncoding('utf8');child.stderr.setEncoding('utf8');
    child.stdout.on('data',chunk=>{stdout+=chunk;if(Buffer.byteLength(stdout)>1024*1024){child.kill();finish(new Error('本机组件回执过大，请查询状态。'));}});
    child.stderr.on('data',chunk=>{stderr=(stderr+chunk).slice(-3000);});
    child.once('error',error=>finish(new Error('无法启动本机组件：'+error.message)));
    child.stdin.on('error',()=>{});
    child.once('close',code=>{
      let value;
      const trimmed=stdout.trim();
      try{value=JSON.parse(trimmed);}catch{
        for(const line of trimmed.split(/\r?\n/u).reverse()){try{value=JSON.parse(line);break;}catch{}}
      }
      if(!value||typeof value!=='object'||Array.isArray(value))return finish(new Error('组件没有返回有效 JSON：'+stderr.slice(-1000)));
      if(code!==0||value.ok===false){value={...value,ok:false,automatic_retry:false};}
      finish(null,value);
    });
    // Once submitted, preserve the finite component receipt; do not kill after a
    // camera/audio/screen request was committed. Dedicated stop tools own cleanup.
    child.stdin.end(input===undefined?'':JSON.stringify(input)+'\n','utf8');
  });
}

export function registerMediaTools(registry,model='q1'){
  const register=(name,title,description,inputSchema,handler)=>registry.registerTool((model==='t1'?'qiyuan_':'qiyuan_q1_')+name,{title,description,inputSchema,
    annotations:{readOnlyHint:readOnlyNames.has(name),destructiveHint:false,idempotentHint:false,openWorldHint:false}},
    (args,extra)=>handler(args,extra.signal));
  const file=z.string().min(1).max(4096).describe('用户明确指定的本机绝对文件路径，不接受网址或网络共享。');
  if(model==='t1'){
    register('audio_capture_check','检查机器人声音回传',
      '通过已认证SSH只读检查T1扬声器回采源，不采集现场麦克风、不录音、不改音量、不开放机器人网络端口。',
      {},(args,signal)=>runComponent('capture',['check'],{signal}));
    register('audio_capture_start','启动机器人声音回传',
      '通过SSH回传T1扬声器播报声，按设备回采映射选择通道（需实机核实是否有环境串音），提供仅本机可访问且需令牌的实时WAV地址，供OBS媒体源读取。无回采源时报错，不退回麦克风；不保存录音、不改系统音量、不安装驱动或开播。',
      {gain:z.number().min(.1).max(10).default(1)},
      (args,signal)=>runComponent('capture',['start','--gain',String(args.gain)],{signal}));
    register('audio_capture_set_gain','调整回传音频增益',
      '仅调整已运行扬声器回采的电脑端软件增益，保持当前音频地址和连接；不改机器人实体音量，不采集电脑麦克风。',
      {gain:z.number().min(.1).max(10)},
      (args,signal)=>runComponent('capture',['gain','--gain',String(args.gain)],{signal}));
    for(const [name,action,title] of [['audio_capture_status','status','查询机器人声音回传'],
      ['audio_capture_stop','stop','停止机器人声音回传']])
      register(name,title,'仅查询或停止当前配置的音频采集实例。停止后释放机器人采集进程，保留视频和其他音频服务。',{},
        (args,signal)=>runComponent('capture',[action],{signal}));
    register('show_image','在机器人屏幕展示图片',
      '将用户指定图片适配为无声视频，自动读取 T1 当前四足/双足形态并复用原厂 display_ui 的屏幕方向处理，两种形态均保持图片原方向，无需方向参数；图片 EXIF 方向自动处理。SDK 的双足摄像头 180° 翻转不适用于屏幕。经已认证 SSH 上传到独立媒体目录，通过现有原厂屏幕服务显示 1～120 秒。形态未知、正在变形或准备期间形态改变时不播放；检测到多个 Flutter 渲染进程时拒绝提交。受理不代表现场显示确认，未知回执不重发。',
      {file_path:file,duration_seconds:z.number().min(1).max(120).default(15)},
      (args,signal)=>runComponent('screen',['show','--service-dir',root],{input:args,signal}));
    register('restore_screen','恢复机器人默认表情','以原生优先级 0 播放平静表情并回默认。',{},
      (args,signal)=>runComponent('screen',['restore','--service-dir',root],{signal}));
    register('screen_check','检查屏幕连接','只读检查屏幕服务和认证，不上传图片。',{},
      (args,signal)=>runComponent('screen',['check','--service-dir',root],{signal}));
  }
  register('audio_check','检查电脑音频播放链路','只读检查原生音频、可选本机文件及已保存认证/RAM桥。不播放、不设置音量、不占麦克风。',
    {file_path:file.optional()},(args,signal)=>runComponent('audio',['check',...(args.file_path?['--file',args.file_path]:[])],{signal}));
  register('setup_audio_bridge','建立或重建音频内存桥','只在用户要求音频桥时复用已保存SSH认证建立RAM桥；不播放、不抢占其他桥、不自动重播歌曲。首次认证请在本机运行prime-cli auth。',{},
    (args,signal)=>runComponent('audio',['setup'],{signal}));
  register('play_audio','通过机器人扬声器播放电脑文件','播放用户指定的本机音频文件，使用RAM音频桥和共享音频设备；不采集麦克风，不更改全局音量。后台任务返回started后用status/stop管理；未知启动结果不重放。',
    {file_path:file,gain:z.number().min(0.05).max(1).default(0.3),seconds:z.number().positive().max(3600).optional()},
    (args,signal)=>runComponent('audio',['play','--file',args.file_path,'--gain',String(args.gain),'--background',...(args.seconds?['--seconds',String(args.seconds)]:[])],{signal}));
  for(const [name,action,title] of [['stop_audio','stop','停止本套件音频'],['audio_status','status','查询本套件音频任务']])
    register(name,title,'仅管理本套件音频播放任务，不停止原生语音或其他控制端。',{},(args,signal)=>runComponent('audio',[action],{signal}));
  for(const [name,action,title] of [['video_start','start','启动机器人本地视频'],['video_stop','stop','停止本套件视频'],
    ['video_status','status','查询机器人本地视频'],['open_video_preview','open','打开本地实时视频预览']])
    register(name,title,'使用机器人已有RTSP流和本地浏览器预览，不占麦克风、不驱动运动。只自动重连视频，不重启机器人服务。停止仅释放当前 CLI 的视频订阅，其他预览、取帧和问候继续使用共享视频。',{},
      (args,signal)=>runComponent('video',[action],{signal}));
  register('camera_snapshot','保存机器人当前画面','按用户要求将新鲜画面保存为本机JPEG；仅此显式截图工具保存图片，默认写套件截图目录。',
    {output:file.optional()},(args,signal)=>runComponent('video',['snapshot',...(args.output?['--output',args.output]:[])],{signal}));
  register('start_auto_greeting','开启机器人自动年龄问候',
    '用户明确要求后启动：检测人脸，按粗年龄分组随机组合欢迎词，低置信度用通用词。无性别判断、不识别身份、不保存人脸；语音回执不明即暂停不重发。dry_run只检测不说话；duration_seconds=0持续运行，用户可随时停止。',
    {dry_run:z.boolean().default(false),duration_seconds:z.number().min(0).max(86400).default(0),quiet_start:z.boolean().default(false).describe('true时先等镜头连续无人再问候新进入者；默认false，沿用原问候启动行为。')},
    (args,signal)=>runComponent('greeting',['start',...(args.dry_run?['--dry-run']:[]),...(args.quiet_start?['--quiet-start']:[]),
      ...(args.duration_seconds?['--duration',String(args.duration_seconds)]:[])],{signal}));
  for(const [name,action,title] of [['stop_auto_greeting','stop','停止自动问候'],['auto_greeting_status','status','查询自动问候'],
    ['check_auto_greeting','check','检查人脸与年龄问候链路']])
    register(name,title,'仅管理或检查本套件的年龄问候；检查不会播报，停止问候保留共用视频。',{},
      (args,signal)=>runComponent('greeting',[action],{signal}));
  register('greeting_preview','预览多样欢迎词','只查看粗年龄组欢迎词组合，不取人脸、不播放声音。',
    {age_group:z.enum(['child','young','adult','older','unknown','multiple']).optional()},
    (args,signal)=>runComponent('greeting',['preview',...(args.age_group?['--age-group',args.age_group]:[])],{signal}));
  for(const [name,action,title] of [['virtual_camera_start','start','启动OBS虚拟摄像头输出'],
    ['virtual_camera_stop','stop','停止本包虚拟摄像头输出'],['virtual_camera_status','status','查询虚拟摄像头输出']])
    register(name,title,'将已有机器人视频输出到本机OBS虚拟摄像头；需要当前系统已安装OBS虚拟设备。缺设备返回needs_component，不安装驱动、不启动直播、不采集麦克风。',{},
      (args,signal)=>runComponent('virtual',[action],{signal}));
  register('media_auth_status','查询音频与屏幕认证状态','只查看本机是否保存当前机器人认证，不返回口令或私钥。首次认证在本机prime-cli auth终端完成。',{},
    (args,signal)=>runComponent('auth',['status','--service-dir',root],{signal}));
}
