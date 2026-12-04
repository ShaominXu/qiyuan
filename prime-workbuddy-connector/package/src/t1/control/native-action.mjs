import {setTimeout as delay} from 'node:timers/promises';
import {callRobotService,getRobotInfo,expectedSerial} from '../../q1/robot-rpc.mjs';

const WBC='BIPED_LOCOMOTION_WBC';
const WBC_VALUE=300;
const motions=Object.freeze({
  wave_hand:{id:1001,area:2,label:'右手挥手'},
  wave_left_hand:{id:1011,area:1,label:'左手挥手'},
  handshake:{id:1002,area:2,label:'右手握手'},
  heart_gesture:{id:2001,area:3,label:'双手比心'},
  happy_emotion:{id:2002,area:3,label:'双手喜悦挥动'},
  talking_gesture:{id:2003,area:3,label:'双手讲话动作'},
});

function requireMotionState(result){
  const info=result?.data?.info;
  if(typeof info?.action_desc!=='string'||typeof info?.status?.value!=='number')
    throw new Error('T1 运动状态回执不完整，未发送预设动作。');
  if(info.status.value!==100)throw new Error(`T1 尚未处于稳定 RUNNING：${info.action_desc}，未发送预设动作。`);
  if(!info.action_desc.startsWith('BIPED_'))throw new Error(`T1 当前为 ${info.action_desc}，独立上肢动作仅允许双足形态。`);
  return info;
}

function requirePlayerIdle(result){
  const response=result?.data?.response;
  if(response?.header?.code!==0||response?.state?.value!==1||![undefined,0].includes(response?.state?.reason))
    throw new Error('T1 原厂动画播放器未确认空闲，跳过新动作。');
}

export function createNativeActionController({rpc=callRobotService,identity=getRobotInfo,
  serial=expectedSerial,pause=delay,now=Date.now}={}){
  async function prepare(signal){
    signal?.throwIfAborted();
    const robot=await identity(signal);
    if(robot?.series!=='T1'||robot?.serial!==serial)throw new Error('机器人身份与已配置的 T1 不匹配，未发送动作。');
    let info=requireMotionState(await rpc('GetMcAction',{},signal));
    if(info.action_desc!==WBC){
      if(info.action_desc!=='BIPED_STAND_DEFAULT')
        throw new Error(`当前模式 ${info.action_desc} 尚无已确认的直接挥手切换路径；请先将 T1 置于双足站立或 WBC 模式。`);
      requirePlayerIdle(await rpc('GetMcPresetMotionState',{request:{header:{},task_id:0}},signal));
      signal?.throwIfAborted();
      const switched=await rpc('SetMcAction',{header:{},source:'sdk_rpc',command:{
        action:{value:WBC_VALUE},action_desc:WBC}},signal);
      const response=switched?.data?.response;
      if(response?.header?.code!==0||response?.state?.value!==1||![undefined,0].includes(response?.state?.reason))
        throw new Error('切换至双足 WBC 未获确认，不发送预设动作。');
      const deadline=now()+15000;
      while(now()<deadline){
        signal?.throwIfAborted();
        info=requireMotionState(await rpc('GetMcAction',{},signal));
        if(info.action_desc===WBC)break;
        if(info.action_desc!=='BIPED_STAND_DEFAULT')throw new Error(`WBC 切换期间状态变为 ${info.action_desc}，停止后续下发。`);
        await pause(200,undefined,{signal});
      }
      if(info.action_desc!==WBC)throw new Error('等待双足 WBC 稳定超时，不发送预设动作。');
    }
    requirePlayerIdle(await rpc('GetMcPresetMotionState',{request:{header:{},task_id:0}},signal));
    const fresh=requireMotionState(await rpc('GetMcAction',{},signal));
    if(fresh.action_desc!==WBC)throw new Error('动作下发前 T1 已离开双足 WBC，未提交预设动作。');
    return {robot,info:fresh};
  }

  async function wait(taskId,signal,timeout=90000){
    if(!Number.isSafeInteger(taskId)||taskId<=0)throw new Error('T1 动作未返回可核对的任务编号，完成状态未知；不重发。');
    const deadline=now()+timeout;
    while(now()<deadline){
      signal?.throwIfAborted();
      const response=(await rpc('GetMcPresetMotionState',{request:{header:{},task_id:taskId}},signal))?.data?.response;
      if(response?.header?.code!==0||![undefined,0].includes(response?.state?.reason))
        throw new Error('查询本次 T1 动作状态失败，完成状态未知；不重发。');
      const state=response?.state?.value;
      if(state===1)return {completed:true,evidence:'native_preset_task_idle',physical_completion_confirmed:false};
      else if(state!==400)throw new Error(`T1 原厂动作状态异常（${state}），完成状态未知；不重发。`);
      await pause(200,undefined,{signal});
    }
    throw new Error('等待 T1 原厂动作结束超时，完成状态未知；不重发。');
  }

  async function run({action='wave_hand',wait_for_completion=false}={},signal){
    const definition=motions[action];
    if(!definition)throw new Error(`当前 T1 动作入口不支持 ${action}。`);
    const {robot}=await prepare(signal);
    signal?.throwIfAborted();
    const submitted=await rpc('SetMcPresetMotion',{header:{},source:'sdk_rpc',
      area:{value:definition.area},motion:{value:definition.id},interrupt:false,ani_path:''},signal);
    const response=submitted?.data?.response;
    if(response?.header?.code!==0||![1,400].includes(response?.state?.value)||![undefined,0].includes(response?.state?.reason))
      throw new Error(`T1 ${definition.label} 未获原厂受理（header.code=${response?.header?.code}, state=${response?.state?.value}）；不重发。`);
    const taskId=response.task_id;
    if(wait_for_completion&&(!Number.isSafeInteger(taskId)||taskId<=0))
      throw new Error('T1 动作已受理但未返回可核对任务编号，不能确认完成；不重发。');
    const completion=wait_for_completion?await wait(taskId,signal):{
      completed:false,evidence:'submission_receipt_only',physical_completion_confirmed:false};
    return {ok:true,model:'T1',action,label:definition.label,motion_id:definition.id,task_id:taskId,
      accepted:true,completion,physical_completion_confirmed:false,robot:{serial:robot.serial,firmware:robot.firmware}};
  }

  return {run,prepare};
}

export const nativeAction=createNativeActionController();
