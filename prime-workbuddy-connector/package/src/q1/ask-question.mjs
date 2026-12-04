import {spawn} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import path from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {createInterface} from 'node:readline';
import {checkSpeech,loadArticle,playTts} from './article.mjs';
import {pythonEnvironment} from '../install/prepare-runtime.mjs';
import {microphoneSession} from './microphone-asr.mjs';
import {projectRoot} from '../paths.mjs';

let active=false;

const comparable=text=>text.normalize('NFKC').replace(/[\p{P}\s]/gu,'').toLowerCase();

export async function askQuestion({question,timeout_seconds,collect_all=false,quick_reply,gestures=true,gesture_variant='auto'},signal,onSpeechReady){
  if(active)throw new Error('已有一个语音问答在进行。');
  active=true;
  const controller=new AbortController();
  const operation=signal?AbortSignal.any([signal,controller.signal]):controller.signal;
  let child,closed,lines,timer,ttsAccepted=false,promptGestures;
  const traceId=randomUUID();
  try{
    const {text}=await loadArticle({text:question});
    const quickText=quick_reply===undefined?undefined:(await loadArticle({text:quick_reply})).text;
    const prompt=comparable(text);
    const isAnswer=value=>typeof value==='string'&&Boolean(comparable(value))&&comparable(value)!==prompt;
    let feedback;
    function replyQuickly(){
      if(!quickText||feedback||signal?.aborted)return;
      const replyTraceId=randomUUID();
      feedback=playTts(quickText,{traceId:replyTraceId,domain:'workbuddy-quick-reply',signal,gestures,gesture_variant})
        .then(playback=>({accepted:true,trace_id:replyTraceId,gestures:playback.gestures}))
        .catch(error=>({accepted:null,trace_id:replyTraceId,error:error.message}));
    }
    async function withFeedback(result){
      if(promptGestures)result={...result,gestures:promptGestures};
      return feedback?{...result,quick_reply:await feedback}:result;
    }
    const settings=JSON.parse((await readFile(process.env.QIYUAN_SUITE_SETTINGS,'utf8')).replace(/^\uFEFF/u,''));
    if(!settings.python_path||settings.transport!=='ssh')throw new Error('请先运行 prime-cli setup 配置 SSH。');
    const audio=await checkSpeech(operation);
    if(!audio.can_speak)throw new Error('机器人当前静音或音量为零。');
    if(audio.robot.series==='Q1'){
      const {answer,callbacks,event_id,language}=await microphoneSession(
        settings.python_path,timeout_seconds,operation,async({installed})=>{
          const spoken=installed?'语音识别已就绪。'+text:text;
          operation.throwIfAborted();
          onSpeechReady?.();
          ttsAccepted=null;
          const playback=await playTts(spoken,{traceId,domain:'workbuddy-ask-question',signal:operation,gestures,gesture_variant});
          promptGestures=playback.gestures;
          ttsAccepted=true;
          await delay(1000+200*[...spoken].length,undefined,{signal:operation});
        },
      );
      if(isAnswer(answer))replyQuickly();
      if(collect_all)return await withFeedback({ok:true,trace_id:traceId,tts_accepted:true,answer,events:callbacks,callbacks});
      if(!isAnswer(answer))
        return await withFeedback({ok:false,error:'录音窗口内没有识别到回答。',trace_id:traceId,tts_accepted:true,callbacks,automatic_retry:false});
      return await withFeedback({ok:true,trace_id:traceId,answer,callbacks,event_id,language,is_final:true});
    }
    const flags=['--ready','--activate'];
    if(collect_all)flags.push('--all');
    child=spawn(settings.python_path,['-B','-X','utf8',path.join(projectRoot,'components','listen_voice.py'),...flags],{
      env:pythonEnvironment(projectRoot),stdio:['pipe','pipe','pipe'],windowsHide:true,signal:operation,
    });
    let failure,diagnostics='';
    child.on('error',error=>{failure=error;});
    child.stdin?.on('error',error=>{failure=error;});
    child.stderr.setEncoding('utf8').on('data',chunk=>{diagnostics=(diagnostics+chunk).slice(-2000);});
    closed=new Promise(resolve=>child.once('close',resolve));
    lines=createInterface({input:child.stdout,crlfDelay:Infinity});
    async function waitFor(matches){
      let onLine;
      const event=new Promise((resolve,reject)=>{
        onLine=line=>{
          try{
            const value=JSON.parse(line);
            if(matches(value))resolve(value);
          }catch(error){reject(error);}
        };
        lines.on('line',onLine);
      });
      try{
        return await Promise.race([event,closed.then(()=>{
          operation.throwIfAborted();
          throw failure??new Error(diagnostics.trim()||'机器人语音订阅已断开。');
        })]);
      }finally{lines.off('line',onLine);}
    }
    timer=setTimeout(()=>controller.abort(new Error('等待机器人语音订阅就绪超时。')),40000);
    await waitFor(value=>value.event==='ready');
    clearTimeout(timer);
    operation.throwIfAborted();
    onSpeechReady?.();
    ttsAccepted=null;
    const playback=await playTts(text,{traceId,domain:'workbuddy-ask-question',signal:operation,gestures,gesture_variant});
    promptGestures=playback.gestures;
    ttsAccepted=true;
    const events=[];
    const complete=new Error('ASR collection complete');
    const startAnswerTimer=()=>{
      clearTimeout(timer);
      const reason=collect_all?complete:new Error('等待用户语音回答超时。');
      timer=setTimeout(()=>controller.abort(reason),timeout_seconds*1000);
    };
    // PlayTts acknowledges queuing. The SDK estimates 200 ms per character.
    await delay(1000+200*[...text].length,undefined,{signal:operation});
    operation.throwIfAborted();
    timer=setTimeout(()=>controller.abort(new Error('等待机器人开启语音交互超时。')),12000);

    let listening=false;
    const result=waitFor(value=>{
      if(!listening){
        if(value.event==='activated'){
          listening=true;
          startAnswerTimer();
        }
        return false;
      }
      if(typeof value.is_final!=='boolean'||typeof value.text!=='string')return false;
      const valid=value.is_final&&isAnswer(value.text);
      if(valid)replyQuickly();
      if(collect_all){
        events.push(value);
        return false;
      }
      return valid;
    });
    child.stdin.end('start\n');
    try{
      const answer=await result;
      return await withFeedback({ok:true,trace_id:traceId,answer:answer.text,event_id:answer.event_id,language:answer.language,is_final:true});
    }catch(error){
      if(error!==complete)throw error;
      return await withFeedback({ok:true,trace_id:traceId,tts_accepted:true,events});
    }
  }catch(error){
    return {ok:false,error:error.message,trace_id:traceId,tts_accepted:ttsAccepted,
      ...(promptGestures?{gestures:promptGestures}:{}),automatic_retry:false};
  }finally{
    clearTimeout(timer);
    lines?.close();
    child?.kill();
    await closed;
    active=false;
  }
}
