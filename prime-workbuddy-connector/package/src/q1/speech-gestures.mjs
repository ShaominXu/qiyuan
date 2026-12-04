import {setTimeout as delay} from 'node:timers/promises';
import {callRobot,getRobotInfo} from './robot-rpc.mjs';
import {withMotionLock} from './motion-lock.mjs';
import {runSshOperation} from './ssh-transport.mjs';

const profiles={
  Q1:{motion:3012,mode:'BIPED_WHOLE_BODY_CTRL',modeValue:1005,
    starts:['BIPED_STAND_DEFAULT','BIPED_WALK_RUN','BIPED_WALK_RUN_DEFAULT']},
  T1:{motion:2024,mode:'BIPED_LOCOMOTION_WBC',modeValue:300,
    starts:['BIPED_STAND_DEFAULT']},
};

function requireRunning(info){
  if(typeof info?.action_desc!=='string'||info.status?.value!==100)
    throw new Error('机器人未回报稳定 RUNNING，跳过讲话动作。');
}

// One native animation per utterance. TTS provides a queue receipt, so this is
// approximate synchronization; never use a text-length timer to replay motions.
export function createSpeechGestures({rpc=callRobot,identity=getRobotInfo,lock=withMotionLock,
  resource=(signal,variant,series='Q1')=>runSshOperation(
    series==='T1'?'t1_speech_resource':'q1_speech_resource',series==='T1'?{}:{variant},signal),
  pause=delay,now=Date.now,random=Math.random}={}){
  return async function speak(playback,{gestures=true,gesture_variant='auto',signal,preparePlayback}={}){
    if(typeof gestures!=='boolean')throw new Error('gestures 须为 true 或 false。');
    if(!['auto','A','B','C'].includes(gesture_variant))throw new Error('gesture_variant 须为 auto/A/B/C。');
    const receipt={enabled:gestures,accepted:false,motion_requests_sent:0,mode_requests_sent:0,
      physical_completion_confirmed:false,automatic_retry:false};
    let entered=false;
    async function run(prepare){
      let profile,aniPath='';
      // Run shared speech preparation after acquiring the motion lock. Never
      // carry an identity snapshot across lock waits or ESR preparation.
      signal?.throwIfAborted();
      const prepared=preparePlayback?await preparePlayback():undefined;
      async function requireNativeIdle(){
        const response=(await rpc('GetMcPresetMotionState',{request:{header:{},task_id:0}},signal)).response;
        if(response?.header?.code!==0||response?.state?.value!==1||
          ![undefined,0].includes(response?.state?.reason))
          throw new Error('原厂动画播放器未确认空闲，跳过讲话动作。');
      }
      if(prepare){
        signal?.throwIfAborted();
        // Identity failures are fatal for both outputs, not a gesture fallback.
        const robot=prepared?.robot??await identity(signal);
        try{
          profile=profiles[robot.series];
          if(!profile)throw new Error('该机型没有讲话动作配置。');
          if(robot.series==='Q1'){
            const variant=gesture_variant==='auto'?['A','B','C'][Math.floor(random()*3)]:gesture_variant;
            profile={...profile,motion:{A:3012,B:3013,C:3014}[variant],variant};
            receipt.variant=variant;
          }else if(!['auto','A'].includes(gesture_variant))throw new Error('该机型暂不支持讲话动作 B/C，跳过动作。');
          receipt.motion_id=profile.motion;
          const info=(await rpc('GetMcAction',{},signal)).info;
          requireRunning(info);
          if(info.action_desc!==profile.mode&&!profile.starts.includes(info.action_desc))
            throw new Error('当前姿态不适合讲话动作，跳过动作。');
          if(robot.series==='Q1'){
            // The App list omits native speech animations on real Q1 firmware.
            // Verify the active model's original ten-joint CSV instead.
            const native=await resource(signal,profile.variant);
            if(native?.available!==true||native.motion_id!==profile.motion||
              !new RegExp(`^/robot/software/mc/bin/cfg/robot/q1_t\\d+d\\d+/res/upper_body_motion/q1_${profile.motion}_讲话动作${profile.variant}\\.csv$`,'u').test(native.ani_path))
              throw new Error(native?.reason||'未核对到当前机型的原厂讲话资源，跳过动作。');
            aniPath=native.ani_path;
            receipt.resource={path:aniPath,source:native.source,duration_seconds:native.duration_seconds};
            await requireNativeIdle();
          }else{
            let library;
            try{library=await rpc('GetMcMotions',{header:{}},signal);}
            catch(error){
              // Some T1 firmwares omit the query service while retaining the
              // native motion and player. Verify the active MC mapping instead.
              if(error.rpcCode!==1007)throw error;
              const native=await resource(signal,undefined,'T1');
              if(native?.available!==true||native.motion_id!==profile.motion||native.writes_sent!==0||
                !/^\/robot\/software\/mc\/bin\/cfg\/robot\/qd1_t\d+d\d+\/res\/biped_upper_motion\/T1_bi_talk_weak\.csv$/u.test(native.ani_path))
                throw new Error(native?.reason||'未核对到当前 T1 的原厂讲话资源，跳过动作。');
              aniPath=native.ani_path;
              receipt.resource={path:aniPath,source:native.source,duration_seconds:native.duration_seconds};
              receipt.library_query_unavailable=true;
              await requireNativeIdle();
            }
            if(library&&!library.motion?.some(item=>String(item.tag)===String(profile.motion)&&item.type?.value===1))
              throw new Error('当前原厂动作库未提供对应讲话动作，跳过动作。');
          }
          const fresh=(await rpc('GetMcAction',{},signal)).info;
          requireRunning(fresh);
          if(fresh.action_desc!==info.action_desc)throw new Error('准备期间运动模式改变，跳过讲话动作。');
          if(info.action_desc!==profile.mode){
            signal?.throwIfAborted();
            receipt.mode_requests_sent++;
            const result=await rpc('SetMcAction',{header:{},source:'sdk_rpc',command:{
              action:{value:profile.modeValue},action_desc:profile.mode}},signal);
            if(result.response?.header?.code!==0||result.response?.state?.value!==1||
              ![undefined,0].includes(result.response?.state?.reason))
              throw new Error('讲话动作前置模式未获受理，不重发。');
            const deadline=now()+15000;
            while(true){
              signal?.throwIfAborted();
              const current=(await rpc('GetMcAction',{},signal)).info;
              if(current?.action_desc===profile.mode&&current.status?.value===100)break;
              if(![info.action_desc,profile.mode].includes(current?.action_desc)||now()>=deadline)
                throw new Error('讲话动作模式切换未确认或被接管，不继续下发。');
              await pause(250,undefined,{signal});
            }
          }
        }catch(error){receipt.reason=error.message;profile=undefined;}
      }
      // Keep this outside the gesture catch: an unknown TTS result must never
      // cause a second speech submission through the text-only fallback.
      signal?.throwIfAborted();
      const result=await playback();
      if(profile){
        try{
          signal?.throwIfAborted();
          const current=(await rpc('GetMcAction',{},signal)).info;
          requireRunning(current);
          if(current.action_desc!==profile.mode)throw new Error('播报时运动模式改变，跳过讲话动作。');
          if(aniPath)await requireNativeIdle();
          signal?.throwIfAborted();
          receipt.motion_requests_sent++;
          receipt.accepted=null;
          const motion=await rpc('SetMcPresetMotion',{header:{},source:'sdk_rpc',area:{value:3},
            motion:{value:profile.motion},interrupt:false,ani_path:aniPath},signal);
          const response=motion.response;
          if(response?.header?.code!==0||![1,400].includes(response?.state?.value)||
            ![undefined,0].includes(response?.state?.reason)){
            receipt.accepted=false;
            throw new Error('讲话动作未获受理，不重发。');
          }
          receipt.accepted=true;
          receipt.task_id=response.task_id;
          receipt.synchronization='approximate_tts_queue_receipt';
        }catch(error){
          if(error.serviceCode!==undefined||error.rpcCode!==undefined)receipt.accepted=false;
          receipt.reason=error.message;
        }
      }
      return {...result,gestures:receipt};
    }
    if(!gestures)return run(false);
    try{return await lock(()=>{entered=true;return run(true);});}
    catch(error){
      if(entered)throw error;
      receipt.reason=error.message;
      return run(false);
    }
  };
}

export const withSpeechGestures=createSpeechGestures();
