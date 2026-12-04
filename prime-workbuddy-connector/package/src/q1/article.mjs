import {open} from 'node:fs/promises';
import path from 'node:path';
import {randomUUID} from 'node:crypto';
import {callRobot,getRobotInfo} from './robot-rpc.mjs';
import {withSpeechGestures} from './speech-gestures.mjs';

export const maxCharacters=4000;
const maxFileBytes=64*1024;

export async function loadArticle({text,file_path}){
  if((typeof text==='string')===(typeof file_path==='string'))throw new Error('请只提供 text 或 file_path 中的一项。');
  let source={type:'text'};
  if(file_path!==undefined){
    if(!path.isAbsolute(file_path)||file_path.replaceAll('\\','/').startsWith('//'))throw new Error('文章文件须为本机的绝对路径，不接受网址或网络共享。');
    if(!['.txt','.md'].includes(path.extname(file_path).toLowerCase()))throw new Error('支持 UTF-8 TXT 和 Markdown；Word、PDF 请先提取正文。');
    const handle=await open(file_path,'r');
    try{
      const info=await handle.stat();
      if(!info.isFile()||info.size>maxFileBytes)throw new Error('文章须为不超过 64 KB 的普通文件。');
      const bytes=Buffer.alloc(maxFileBytes+1);let length=0;
      while(length<bytes.length){const result=await handle.read(bytes,length,bytes.length-length,null);if(!result.bytesRead)break;length+=result.bytesRead;}
      if(length>maxFileBytes)throw new Error('文章文件超过 64 KB。');
      try{text=new TextDecoder('utf-8',{fatal:true}).decode(bytes.subarray(0,length));}
      catch{throw new Error('文章文件须使用 UTF-8 编码。');}
    }finally{await handle.close();}
    source={type:'file',file_path};
  }
  if(typeof text!=='string'||/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/u.test(text))throw new Error('文章包含不支持的控制字符。');
  // Native TTS takes one text item. Retain wording and flatten paragraph spacing.
  text=text.replace(/^\uFEFF/u,'').replace(/\s+/gu,' ').trim();
  const characters=[...text].length;
  if(!characters)throw new Error('文章正文为空。');
  if(characters>maxCharacters)throw new Error('单次最多 4000 字；请将长文章按段落分成不超过 4000 字的部分，听完上一部分后再朗读下一部分。');
  return {text,characters,source};
}

export async function checkSpeech(signal){
  const robot=await getRobotInfo(signal);
  const [volumeData,muteData]=await Promise.all([callRobot('GetVolume',{},signal),callRobot('GetMute',{},signal)]);
  const volume=volumeData.audio_volume,muted=muteData.is_mute;
  if(!Number.isFinite(volume)||volume<0||typeof muted!=='boolean')throw new Error('未取得有效的音量和静音状态。');
  return {ok:true,robot,volume,muted,can_speak:volume>0&&!muted,speech_requests_sent:0,robot_files_modified:false};
}

export async function readArticle(args,signal){
  if(!args||typeof args!=='object'||Array.isArray(args))throw new Error('朗读请求须为 JSON 对象。');
  if(args.check_only!==undefined&&typeof args.check_only!=='boolean')throw new Error('check_only 须为 true 或 false。');
  if(args.gestures!==undefined&&typeof args.gestures!=='boolean')throw new Error('gestures 须为 true 或 false。');
  const article=await loadArticle(args);
  const base={characters:article.characters,source:article.source,text_preview:[...article.text].slice(0,80).join('')};
  if(args.check_only===true)return {...await checkSpeech(signal),...base,mode:'check',accepted:false,
    gestures:{enabled:args.gestures??true,accepted:false,motion_requests_sent:0,mode_requests_sent:0}};
  if(signal?.aborted)throw new Error('操作已取消，未提交朗读。');
  let audio;
  const traceId=randomUUID();
  const playback=await playTts(article.text,{traceId,domain:'workbuddy-article-demo',signal,gestures:args.gestures??true,gesture_variant:args.gesture_variant??'auto',
    preparePlayback:async()=>{
      audio=await checkSpeech(signal);
      if(!audio.can_speak)throw new Error('机器人当前静音或音量为零，请先在原生 App 中调整后再朗读。');
      return audio;
    }});
  return {...audio,...base,mode:'read',accepted:true,trace_id:traceId,speech_requests_sent:1,playback_completion_confirmed:false,
    gestures:playback.gestures,note:'机器人已接受正文并异步播报；讲话动作按语音受理回执近似配合，回执不表示已经读完。'};
}

export async function playTts(text,{traceId,domain,signal,gestures=true,gesture_variant='auto',preparePlayback}){
  return withSpeechGestures(()=>submitTts(text,{traceId,domain,signal}),{gestures,gesture_variant,signal,preparePlayback});
}

async function submitTts(text,{traceId,domain,signal}){
  let result;
  try{
    result=await callRobot('PlayTts',{header:{},tts_req:{text,priority_level:{value:6},priority_weight:0,
      domain,trace_id:traceId,is_interrupted:false}},signal);
  }catch(error){
    throw new Error('朗读回执未确认，可能已进入队列；不自动重发。trace_id='+traceId+'。'+error.message);
  }
  if(result.tts_resp?.is_success!==true)throw new Error('机器人未返回成功朗读回执，不自动重发。trace_id='+traceId);
  return result;
}
