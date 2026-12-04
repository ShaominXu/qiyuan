'use strict';
const $ = id => document.getElementById(id);
const owner = crypto.randomUUID();
let token = '', snapshot = null, armed = false, sending = false, lastEvent = 0, toastTimer, lastJobStatus = '';
let held = null;
const names = {1:'被动模式',2:'阻尼保护',101:'四足站立',102:'四足控制',10:'双足起立中',20:'四足转换中',300:'双足站立'};
const jobNames = {quadruped:'四足站立',biped:'双足起立',turn:'原地转向',move:'前进 / 后退'};
function busy(){return snapshot?.job && ['running','stopping'].includes(snapshot.job.status);}
function toast(text, error=false){$('toast').textContent=text;$('toast').classList.toggle('error',error);$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,5500);}
async function api(path, data){
  const response=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':token},body:JSON.stringify(data||{}),cache:'no-store'});
  const value=await response.json(); if(!response.ok)throw new Error(value.error||'请求失败');return value;
}
function showConnection(){ $('connectionError').textContent=snapshot?.error||''; $('connectionDialog').showModal(); }
function disarm(){armed=false;$('arm').checked=false;}
function render(){
  const s=snapshot;if(!s)return;
  const live=s.connected && s.state_age!==null && s.state_age<3;
  const moving=busy();
  if(!s.connected)disarm();
  $('connectionStatus').textContent=s.connecting?'连接中':s.connected?(live?'已连接':'反馈过期'):'未连接';
  $('statusDot').classList.toggle('online',live);
  $('connectionDetail').textContent=s.connected?`${s.host} · SSH 已建立`:s.connecting?'正在启动 ROS 2 状态查询':'等待建立 SSH 连接';
  $('connectButton').innerHTML=s.connected?'<span>⌁</span> 设备已连接 <span>↗</span>':'<span>⌁</span> 连接设备 <span>↗</span>';
  const mode=live?(names[s.state?.value]||s.state?.name||'未知模式'):'等待反馈';
  $('modeName').textContent=mode;
  $('modeDetail').textContent=live?`模式 ${s.state.value} · ${s.state.status===100?'RUNNING':'切换中 / '+s.state.status}`:'以机载状态为准';
  const feedback=live && s.telemetry_age<2 && s.telemetry?.feedback_age!==null && s.telemetry?.feedback_age<.5;
  $('yaw').textContent=feedback && s.telemetry?.yaw!==null?s.telemetry.yaw.toFixed(1):'—';
  $('yawDetail').textContent=feedback?`实时反馈 · ${s.telemetry.angular_velocity.toFixed(3)} rad/s`:'里程计 / 等待有效反馈';
  $('controlStatus').textContent=live && s.state?.value===2?'保护锁定':moving?(s.job.status==='stopping'?'正在停止':'执行中'):armed?'已启用':'未启用';
  $('controlDetail').textContent=moving?(s.job.message||jobNames[s.job.command.action]):armed?'动作已解锁 · 现场急停优先':'查看状态无需启用控制';
  $('sceneMode').textContent=live?`${mode} · ${s.state.status===100?'就绪':'过渡中'}`:'等待机载状态';
  $('sceneBadge').textContent=moving?'执行中':live?'在线 · LIVE':'等待连接';
  $('deviceHost').textContent=s.host;
  const enabled=live && s.state?.status===100 && armed && !moving && !sending;
  $('quadruped').disabled=!(enabled && [1,101,102,300].includes(s.state?.value));
  $('biped').disabled=!(enabled && [101,102,300].includes(s.state?.value));
  for(const id of ['forward','backward','left','right']){
    $(id).disabled=!(enabled && s.state?.value===300 && feedback) && held?.button!==id;
    $(id).classList.toggle('held',held?.button===id);
  }
  $('driveStatus').textContent=live && s.state?.value===2?'阻尼保护中：请现场检查机器人和急停状态':live && !feedback?'里程计反馈不可用，移动已锁定':moving && s.job.command.action==='move'?`${s.job.message} · 位移约 ${(s.job.progress?.distance||0).toFixed(2)} 米`:!armed?'等待启用控制':s.state?.value!==300?'请先切换为双足站立':'按住按钮或 W / S 移动，松开停止';
  if(held?.jobId && s.job?.id===held.jobId && !['running','stopping'].includes(s.job.status)) releaseHold();
  $('quadruped').classList.toggle('current',live && s.state?.value===101);
  $('biped').classList.toggle('current',live && s.state?.value===300);
  $('stop').disabled=!s.connected;
  $('quickStop').disabled=!s.connected;
  $('arm').disabled=!live;
  $('disconnect').disabled=!(s.connected||s.connecting)||moving;
  $('submitConnection').disabled=s.connected||s.connecting;
  for(const id of ['host','username','password'])$(id).disabled=s.connected||s.connecting;
  $('armHint').textContent=armed?'现场安全已确认 · 关闭页面会停止移动':'我已确认周围安全，并可随时操作现场急停';
  const progress=s.job?.command?.action==='turn'?(s.job.result?.degrees??s.job.progress?.degrees??0):0;
  $('angleProgress').textContent=Math.max(0,progress).toFixed(progress?1:0)+'°';
  let notice='';
  if(s.error)notice=s.error;
  else if(s.connected&&!live)notice='状态反馈已过期，动作已锁定。请检查机器人连接。';
  else if(live && s.state?.value===2)notice='机器人处于阻尼保护模式（DAMPING_DEFAULT），运动控制已锁定。请检查本体姿态与急停状态；控制台不会自动解除保护。'+(!feedback?' 里程计反馈也已中断。':'');
  else if(live && !feedback)notice='里程计反馈已中断或不可用，前进、后退和转向已锁定。SSH 在线不代表运动反馈正常。';
  else if(moving)notice=`${jobNames[s.job.command.action]}：${s.job.message||'执行中'}${s.job.command.action==='turn'?' · '+progress.toFixed(1)+'°':''}`;
  else if(s.job && ['failed','unknown','cancelled'].includes(s.job.status))notice=s.job.message;
  $('notice').textContent=notice;$('notice').hidden=!notice;
  if(s.job){const key=s.job.id+s.job.status;if(key!==lastJobStatus && ['done','failed','cancelled','unknown'].includes(s.job.status)){toast(s.job.message,s.job.status==='failed'||s.job.status==='unknown');lastJobStatus=key;}}
  if(s.events.length && s.events[s.events.length-1].id!==lastEvent){
    lastEvent=s.events[s.events.length-1].id;$('logs').replaceChildren();
    s.events.slice().reverse().forEach(event=>{const row=document.createElement('div');row.className='log-row';const time=document.createElement('span');time.className='log-time';time.textContent=new Date(event.time*1000).toLocaleTimeString('zh-CN',{hour12:false});const level=document.createElement('span');level.className='log-level '+event.level;level.textContent=event.level.toUpperCase();const text=document.createElement('span');text.className='log-text';text.textContent=event.message;row.append(time,level,text);$('logs').append(row);});
  }
  $('logCount').textContent=String(s.events.length);
}
async function poll(){
  try{const response=await fetch('/api/state',{cache:'no-store'});if(!response.ok)throw new Error('状态查询失败');snapshot=await response.json();render();}
  catch(e){releaseHold();disarm();document.querySelectorAll('#quadruped,#biped,#left,#right,#forward,#backward,#arm').forEach(el=>el.disabled=true);$('connectionStatus').textContent='服务离线';$('statusDot').classList.remove('online');$('notice').textContent='本地服务不可达，已锁定动作。移动将在心跳超时后停止；如有异常请使用现场急停。';$('notice').hidden=false;}
  finally{setTimeout(poll,500);}
}
async function command(action){
  if(sending||busy()||!armed)return;
  sending=true;render();
  try{const job=await api('command',{action,owner,armed});snapshot.job=job;toast('指令已提交：'+jobNames[action]);}
  catch(e){toast(e.message,true);}finally{sending=false;render();}
}
async function stop(){releaseHold();try{await api('stop');toast('停止请求已发送；姿态过渡由机载控制器完成');}catch(e){toast(e.message,true);}}
async function startHold(button){
  if(held||sending||busy()||!armed||$(button).disabled)return;
  const current={button,jobId:null,released:false};held=current;sending=true;render();
  try{
    const job=await api('command',{action:['left','right'].includes(button)?'turn':'move',direction:button,owner,armed});
    current.jobId=job.id;snapshot.job=job;
    if(current.released)await api('release',{id:job.id,owner});
    else await api('hold',{id:job.id,owner});
  }catch(e){if(held===current)held=null;current.released=true;toast(e.message,true);}
  finally{sending=false;render();}
}
function releaseHold(){
  const current=held;if(!current)return;
  held=null;current.released=true;
  if(current.jobId)api('release',{id:current.jobId,owner}).catch(()=>{});
  $(current.button).classList.remove('held');
}
for(const id of ['forward','backward','left','right']){
  $(id).addEventListener('pointerdown',event=>{if(event.button!==0)return;event.preventDefault();if(!$(id).disabled){$(id).setPointerCapture(event.pointerId);startHold(id);}});
  $(id).addEventListener('lostpointercapture',releaseHold);
  $(id).addEventListener('contextmenu',event=>event.preventDefault());
}
window.addEventListener('pointerup',releaseHold);
window.addEventListener('pointercancel',releaseHold);
window.addEventListener('blur',()=>{releaseHold();if(busy())stop();});
document.addEventListener('keydown',event=>{
  if(!['KeyW','KeyS','KeyA','KeyD'].includes(event.code)||event.repeat||event.ctrlKey||event.metaKey||event.altKey||['INPUT','TEXTAREA'].includes(document.activeElement.tagName)||$('connectionDialog').open)return;
  event.preventDefault();startHold({KeyW:'forward',KeyS:'backward',KeyA:'left',KeyD:'right'}[event.code]);
});
document.addEventListener('keyup',event=>{if(['KeyW','KeyS','KeyA','KeyD'].includes(event.code))releaseHold();});
setInterval(()=>{if(held?.jobId&&!document.hidden)api('hold',{id:held.jobId,owner}).catch(()=>releaseHold());},150);
$('connectButton').onclick=$('navConnection').onclick=showConnection;
$('closeDialog').onclick=()=>$('connectionDialog').close();
$('navOverview').onclick=()=>window.scrollTo({top:0,behavior:'smooth'});
$('navLogs').onclick=()=>$('activity').scrollIntoView({behavior:'smooth',block:'center'});
$('connectionForm').onsubmit=async event=>{event.preventDefault();$('submitConnection').disabled=true;$('connectionError').textContent='';try{await api('connect',{host:$('host').value.trim(),username:$('username').value.trim(),password:$('password').value});$('password').value='';$('connectionDialog').close();toast('正在连接机器人…');}catch(e){$('connectionError').textContent=e.message;$('submitConnection').disabled=false;}};
$('disconnect').onclick=async()=>{try{await api('disconnect');disarm();$('connectionDialog').close();toast('已断开连接');}catch(e){$('connectionError').textContent=e.message;}};
$('arm').onchange=()=>{armed=$('arm').checked;if(!armed){releaseHold();if(busy()||sending)stop();}render();};
$('quadruped').onclick=()=>command('quadruped');$('biped').onclick=()=>command('biped');$('stop').onclick=stop;
$('quickStop').onclick=stop;
document.addEventListener('keydown',event=>{if(event.code==='Space'&&!event.repeat&&!['INPUT','TEXTAREA'].includes(document.activeElement.tagName)&&!$('connectionDialog').open){event.preventDefault();if(snapshot?.connected)stop();}});
function leave(){releaseHold();disarm();if((busy()||sending)&&token)fetch('/api/stop',{method:'POST',headers:{'Content-Type':'application/json','X-Console-Token':token},body:'{}',keepalive:true}).catch(()=>{});}
window.addEventListener('pagehide',leave);
document.addEventListener('visibilitychange',()=>{if(document.hidden)leave();render();});
$('exportLogs').onclick=()=>{const blob=new Blob([JSON.stringify(snapshot?.events||[],null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='qiyuan-events-'+new Date().toISOString().slice(0,10)+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
setInterval(()=>{$('clock').textContent=new Date().toLocaleTimeString('zh-CN',{hour12:false});if(token&&!document.hidden)api('heartbeat',{owner}).catch(()=>{});},500);
fetch('/api/bootstrap',{cache:'no-store'}).then(r=>{if(!r.ok)throw new Error('控制台初始化失败');return r.json();}).then(data=>{token=data.token;poll();}).catch(error=>toast(error.message,true));

let cameraEnabled=true, cameraUrl=null, cameraGeneration=0, cameraStarted=0, cameraFrameAt=0;
function clearCamera(message){
  $('cameraImage').hidden=true;$('cameraOverlay').hidden=false;$('cameraMessage').textContent=message;
  $('cameraBadge').textContent=cameraEnabled?'等待画面':'已暂停';$('cameraTime').textContent='';
  $('cameraImage').removeAttribute('src');if(cameraUrl){URL.revokeObjectURL(cameraUrl);cameraUrl=null;}
}
async function cameraLoop(){
  const generation=cameraGeneration;
  try{
    if(!token||!snapshot?.connected){clearCamera('请先连接机器人');return;}
    if(!cameraEnabled||document.hidden){clearCamera(cameraEnabled?'页面隐藏，预览已暂停':'画面已暂停');return;}
    if(Date.now()-cameraStarted>5000){await api('camera/start',{camera:$('cameraSelect').value});cameraStarted=Date.now();}
    const response=await fetch('/api/camera/frame',{headers:{'X-Console-Token':token},cache:'no-store',signal:AbortSignal.timeout(2500)});
    if(!response.ok){const value=await response.json();throw new Error(value.error||'视频流暂不可用');}
    const blob=await response.blob();
    if(generation!==cameraGeneration||!cameraEnabled||document.hidden)return;
    cameraFrameAt=Date.now();const previous=cameraUrl;cameraUrl=URL.createObjectURL(blob);$('cameraImage').src=cameraUrl;
    $('cameraImage').hidden=false;$('cameraOverlay').hidden=true;$('cameraBadge').textContent='实时预览 · LIVE';
    $('cameraTime').textContent='接收 '+new Date().toLocaleTimeString('zh-CN',{hour12:false});
    if(previous)URL.revokeObjectURL(previous);
  }catch(error){if(generation===cameraGeneration)clearCamera(error.message);}
  finally{setTimeout(cameraLoop,200);}
}
$('cameraSelect').onchange=()=>{cameraGeneration++;cameraStarted=0;clearCamera('正在切换摄像头…');};
$('cameraToggle').onclick=()=>{cameraEnabled=!cameraEnabled;cameraGeneration++;cameraStarted=0;$('cameraToggle').textContent=cameraEnabled?'暂停画面':'开启画面';if(!cameraEnabled){clearCamera('画面已暂停');api('camera/stop').catch(()=>{});}};
$('cameraRotate').onclick=()=>{const rotated=$('cameraImage').classList.toggle('rotated');$('cameraRotate').setAttribute('aria-pressed',String(rotated));};
$('cameraRetry').onclick=()=>{cameraEnabled=true;cameraStarted=0;cameraGeneration++;$('cameraToggle').textContent='暂停画面';clearCamera('重新连接视频流…');};
cameraLoop();

setInterval(()=>{if(!$('cameraImage').hidden && Date.now()-cameraFrameAt>2500)clearCamera('画面更新中断，已隐藏过期画面');},500);
