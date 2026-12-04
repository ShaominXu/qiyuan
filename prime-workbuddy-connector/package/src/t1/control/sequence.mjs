import {performance} from 'node:perf_hooks';
import {callRobotService,host,expectedSerial as serial,port} from '../../q1/robot-rpc.mjs';
import {createMotionController,planRoute} from './robot-motion.mjs';
import {rotateRobot} from './robot-velocity.mjs';
import {runSshOperation} from '../../q1/ssh-transport.mjs';
import {readMotionProfile} from './motion-profile.mjs';

const WBC='BIPED_LOCOMOTION_WBC';
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
export const choreography=Object.freeze({rotation_seconds:30,angular_speed:0.5,
  speed_limit_source:'local_velocity_api',
  keep_hand_raised_during_rotation:true,control_mode:'normal',priority:30});

export function validateOptions(options={}) {
  if (!['right','left'].includes(options.hand??'right')) throw new Error('hand 只能为 right 或 left。');
  if (!['left','right'].includes(options.turn??'left')) throw new Error('turn 只能为 left 或 right。');
  if (options.prepare_biped!==undefined && typeof options.prepare_biped!=='boolean') throw new Error('prepare_biped 必须为布尔值。');
  return {...options,hand:options.hand??'right',turn:options.turn??'left',prepare_biped:options.prepare_biped??false};
}

// RUNNING=400 is a normal asynchronous submission only with a successful
// header/reason. Neither RUNNING nor SUCCESS proves physical completion.
export function upperSubmission(result) {
  const response=result?.data?.response;
  const code=response?.header?.code,value=response?.state?.value,reason=response?.state?.reason;
  if (code!==0 || ![1,400].includes(value) || (reason!==undefined && reason!==0)) {
    throw new Error(`上肢动作回执未通过（header.code=${code}，state=${value}，reason=${reason??'未提供'}），不重发。`);
  }
  return {accepted:true,submission_state:value,submission_state_name:value===400?'RUNNING':'SUCCESS',
    execution_completed:false,task_id:response.task_id};
}

export function createSequenceController(dependencies={}) {
  const rpc=dependencies.rpc||callRobotService,pause=dependencies.pause||delay;
  const now=dependencies.now||(()=>performance.now());
  const prepare=dependencies.prepare|| (async options=>{
    const bodyController=createMotionController(rpc,pause,dependencies.updateVideo,options.signal);
    const info=(await rpc('GetMcAction')).data?.info;
    // Already-biped stand/animation modes still need WBC before velocity. A
    // form-only request intentionally skips this posture change, so do it here.
    if (info?.action_desc?.startsWith('BIPED_')) {
      await bodyController.posture({posture:'stand',scene_clear:options.scene_clear});
    }
    return bodyController.transform(options);
  });
  const rotate=dependencies.rotate||rotateRobot;
  const readProfile=dependencies.readProfile||readMotionProfile;
  const resource=dependencies.resource||((motion_id,signal)=>runSshOperation('t1_speech_resource',{motion_id},signal));
  async function identity() {
    if(!Number.isInteger(port))throw new Error('速度通道端口配置异常。');
    const r=await rpc('GetRobotState');
    if (r.data?.series!=='T1' || r.data?.sn!==serial) throw new Error('机器人身份不匹配，未发送动作。');
    return r.data;
  }
  async function state() {
    const info=(await rpc('GetMcAction')).data?.info;
    if (typeof info?.action_desc!=='string' || typeof info.status?.value!=='number') throw new Error('运动状态回执不完整。');
    return info;
  }
  function requireWbc(info) {
    if (info?.action_desc!==WBC || info.status?.value!==100) throw new Error(`动作被外部控制或保护状态打断：${info?.action_desc||'未知'}，停止后续下发。`);
  }
  async function upperState() {
    const response=(await rpc('GetMcPresetMotionState',{request:{header:{},task_id:0}})).data?.response;
    const value=response?.state?.value,reason=response?.state?.reason;
    if (response?.header?.code!==0 || ![1,400].includes(value) || (reason!==undefined && reason!==0)) {
      throw new Error(`上肢动作状态异常（header=${response?.header?.code}, state=${value}），停止后续下发。`);
    }
    return value;
  }
  async function available(hand,signal) {
    const motion_id=hand==='right'?2046:2045;
    let r;
    try{r=await rpc('GetMcMotions',{header:{}});}
    catch(error){
      if(error.rpcCode!==1007)throw error;
      const native=await resource(motion_id,signal);
      const filename=hand==='right'?'Single_hand_right_lift.csv':'Single_hand_left_lift.csv';
      if(native?.available!==true||native.motion_id!==motion_id||native.animation_type!=='hold'||native.writes_sent!==0||
        !/^\/robot\/software\/mc\/bin\/cfg\/robot\/qd1_t\d+d\d+\/res\/biped_upper_motion\/Single_hand_(left|right)_lift\.csv$/u.test(native.ani_path)||
        !native.ani_path.endsWith('/'+filename))throw new Error(native?.reason||'未核对到原厂举臂保持资源。');
      return {motion_id,library_query_unavailable:true,motion_resource:native};
    }
    if (!r.data?.motion?.some(item=>String(item.tag)===String(motion_id) && item.type?.value===1)) throw new Error(`未找到已核对的 ${hand} 举手动作 ${motion_id}。`);
    return {motion_id};
  }
  async function check(options={}) {
    const o=validateOptions(options);const robot=await identity();const info=await state();
    if (info.status.value!==100) throw new Error(`当前 ${info.action_desc} 尚未处于 RUNNING。`);
    const route=planRoute(info.action_desc,WBC,info.action_desc===WBC?undefined:await readProfile(o.signal)),motion=await available(o.hand,o.signal),upper=await upperState();
    const source=(await rpc('GetCurrentInputSource')).data?.input_source;
    if(typeof source?.name!=='string'||!Number.isFinite(source?.priority))throw new Error('控制来源查询接口不可用，无法监测旋转控制权；未开始举臂或旋转。');
    return {host,serial,firmware:robot.software_version,hand:o.hand,turn:o.turn,...motion,...choreography,
      reported_state:info,upper_state:upper,upper_idle:upper===1,preparation_required:route.length>0,
      preparation_authorized:o.prepare_biped,preparation_route:route,ready:upper===1&&(route.length===0||o.prepare_biped),
      readiness_scope:'read_only_preflight_not_execution_confirmation',reported_input_source:source,input_source_active:null,
      sequence:['prepare_biped_if_needed','raise_hand_to_hold','rotate_30_seconds_while_hand_stays_raised','stop_rotation','lower_arms'],
      robot_control_requests_sent:0,
      note:'先完成约6秒原生举臂，再保持举臂原地旋转30秒，转停后归位。角速度请求0.5为当前本机速度接口上限，并非已测量的硬件极限。只读检查不能证明控制权或实体动作。'};
  }
  async function run(options,signal,progress=()=>{}) {
    const o=validateOptions(options);
    if (o.scene_clear!==true) throw new Error('请确认地面平整，举手、变形和旋转范围无障碍且无人靠近。');
    const result={skill:'robot-raise-hand-dance',completed:false,interrupted:false,
      hand:o.hand,turn:o.turn,...choreography,steps:[],physical_motion_verified:false};
    let stage='preflight',lowerAttempted=false,raiseStarted=0,busySeen=false;
    let rotationInvoked=false,velocityControlAttempted=false;
    let upperAmbiguous=false,rotationCleanup;
    const setStage=value=>{stage=value;progress({event:'stage',stage});};
    const cancelled=()=>({...result,interrupted:true,stage,end_reason:'stop_requested'});
    async function sendUpper(value,interrupt) {
      const response=await rpc('SetMcPresetMotion',{header:{},source:'sdk_rpc',
        area:{value:value===0?3:o.hand==='right'?2:1},motion:{value},interrupt,ani_path:''});
      const submitted=upperSubmission(response);
      result.steps.push({requested:'SetMcPresetMotion',motion_id:value,...submitted});
      progress({event:'upper_submission',stage,motion_id:value,...submitted});return submitted;
    }
    async function observeUpper() {
      let upper;try {upper=await upperState();} catch(error) {upperAmbiguous=true;throw error;}
      if (!result.raise_accepted) {
        if (upper!==1) {upperAmbiguous=true;throw new Error('旋转期间有其他上肢动作进入，停止继续转圈。');}
        return;
      }
      if (result.raise_controller_completed) {
        if (upper!==1) {upperAmbiguous=true;throw new Error('举臂完成后上肢状态又发生变化，停止继续转圈。');}
        return;
      }
      busySeen||=upper===400;
      if (upper===1 && busySeen) {
        if (now()-raiseStarted<5800) {upperAmbiguous=true;throw new Error('举手流程提前结束，可能被外部动作打断。');}
        result.raise_controller_completed=true;setStage('hand_raised');
      }
    }
    const stoppedOwnSource=()=>rotationCleanup?.zero_velocity_sent_at_end===true && rotationCleanup?.input_source_released===true;
    async function lowerArms() {
      const needsVelocityCleanup=rotationInvoked && (velocityControlAttempted ||
        rotationCleanup?.nonzero_velocity_requests_sent>0 || result.rotation!==undefined);
      if (needsVelocityCleanup && !stoppedOwnSource()) throw new Error('未确认速度归零与本机输入源释放，不追加手臂归位。');
      if (upperAmbiguous) throw new Error('上肢状态归属不明，不打断可能来自其他控制端的动画。');
      requireWbc(await state());await observeUpper();setStage('lower_arms');
      // Home our accepted animation after turning ends, or when cancelled
      // before any velocity was requested. No torque/power settings are changed.
      lowerAttempted=true;await sendUpper(0,true);
      const started=now();let busy=false,idleCount=0;
      while (now()-started<15000) {
        requireWbc(await state());const upper=await upperState();
        busy||=upper===400;idleCount=upper===1?idleCount+1:0;
        if (busy && idleCount>=2) {result.arms_returned_idle=true;result.arm_cleanup_required=false;return;}
        await pause(200);
      }
      throw new Error('未确认手臂归位流程完成，请查询现场状态；不重发归位。');
    }
    try {
      const plan=await check({...o,signal});
      if (!plan.upper_idle) throw new Error('已有上肢动作正在执行，未打断该动作。');
      if (signal?.aborted) return cancelled();
      if (plan.preparation_required) {
        if (!o.prepare_biped) throw new Error('本组合需要双足 WBC；请选择双足准备或先变为双足。');
        setStage('prepare_biped');const transformed=await prepare({target:'biped',scene_clear:true,signal});
        result.steps.push({requested:'prepare_biped',result:transformed});
        if (transformed.completed!==true) throw new Error('双足准备或摄像头校正未完成，停止本组合。');
        if (signal?.aborted) return cancelled();
      }
      requireWbc(await state());
      if (await upperState()!==1) throw new Error('旋转前有其他上肢动作进入，停止本组合。');
      if (signal?.aborted) return cancelled();
      setStage('raise_hand');
      const submitted=await sendUpper(plan.motion_id,false);
      result.raise_accepted=true;result.arm_cleanup_required=true;
      result.raise_submission_state=submitted.submission_state;raiseStarted=now();
      while (now()-raiseStarted<18000 && !result.raise_controller_completed) {
        requireWbc(await state());await observeUpper();
        if (signal?.aborted) {await lowerArms();return cancelled();}
        if (!result.raise_controller_completed) await pause(200);
      }
      if (!result.raise_controller_completed) throw new Error('未确认举手流程完成；不开始旋转，请核对手臂状态。');
      result.raise_elapsed_seconds=(now()-raiseStarted)/1000;
      requireWbc(await state());await observeUpper();
      if (signal?.aborted) {await lowerArms();return cancelled();}
      setStage('rotate_with_hand_raised');
      const guardedRpc=async(service,payload)=>{
        if (service==='SetMcAction' || service==='SetMcPresetMotion') throw new Error('速度模块不能切换身体或上肢动作。');
        if (service==='SetMcInputSource' && payload?.action?.value===1001) velocityControlAttempted=true;
        const r=await rpc(service,payload);
        if (service==='GetMcAction') {requireWbc(r.data?.info);await observeUpper();}return r;
      };
      rotationInvoked=true;
      const rotation=await rotate({direction:o.turn==='left'?'turn_left':'turn_right',speed:choreography.angular_speed,
        duration_seconds:choreography.rotation_seconds,scene_clear:true,control_mode:'normal'},signal,{rpc:guardedRpc});
      result.rotation=rotation;rotationCleanup=rotation;
      result.rotation_requests_completed=Boolean(rotation.completed&&!rotation.interrupted&&rotation.input_source_ownership_verified);
      result.interrupted=Boolean(signal?.aborted||rotation.interrupted);
      if (!stoppedOwnSource()) throw new Error('速度清理回执不完整，不能确认本机旋转流已结束。');
      if (result.raise_accepted) await lowerArms();
      result.completed=Boolean(result.rotation_requests_completed&&result.raise_controller_completed&&result.arms_returned_idle&&!result.interrupted);
      setStage('finished');
      return {...result,stage,end_reason:result.interrupted?'stop_requested':result.completed?'rotation_duration_reached':'raise_not_confirmed',
        message:result.completed?'先举臂完成，再以本机接口上限0.5发送30秒旋转速度；归零并释放输入源后手臂归位。未测量实体角度或圈数。':'组合未完整完成；请根据举臂、速度清理和归位回执核对现场状态。'};
    } catch(error) {
      const failedStage=stage;rotationCleanup||=error.rotation_cleanup;
      if (rotationCleanup) result.rotation_cleanup=rotationCleanup;
      if (result.raise_accepted && !lowerAttempted) {
        try {await lowerArms();} catch(cleanupError) {result.arm_cleanup_required=true;result.arm_cleanup_error=cleanupError.message;}
      }
      error.sequence_result={...result,stage:failedStage,completed:false,interrupted:Boolean(signal?.aborted),error:error.message};throw error;
    }
  }
  return {check,run};
}
export const sequence=createSequenceController();
