import {runSshOperation} from '../../q1/ssh-transport.mjs';
import {callRobotService, host,expectedSerial} from '../../q1/robot-rpc.mjs';
import {stateDirectory} from './config.mjs';
import {existsSync,readFileSync} from 'node:fs';
import {writeFile,rename,mkdir} from 'node:fs/promises';
import {join,dirname} from 'node:path';

export const cameraServoPositions = Object.freeze({biped:90, quadruped:0});
export const cameraServoSpeed = 200; // SetServo.srv: steps/s; each step is 0.225 degrees.
const stableModes = Object.freeze({
  biped:['BIPED_STAND_DEFAULT','BIPED_LOCOMOTION_WBC'],
  quadruped:['QUADRUPED_STAND_DEFAULT','QUADRUPED_LOCOMOTION_DEFAULT']
});
const delay = ms => new Promise(resolve=>setTimeout(resolve,ms));
async function nativeServo(input,signal) {
  const result=await runSshOperation('head_servo',input,signal);
  if(result.ok!==true)throw new Error(result.error||'摄像头原生服务结果未确认；不重发。');
  return result;
}

export async function setLocalCameraOrientation(target) {
  const directory=stateDirectory;
  const destination=join(directory,'camera-orientation.json');
  const temporary=destination+'.'+process.pid+'.tmp';
  const config={app_id:'qiyuan-t1-camera-orientation',host,serial:expectedSerial,camera:'head_stereo_left',
    target,rotation_degrees:target==='biped'?180:0,updated_at:new Date().toISOString()};
  try {await mkdir(directory,{recursive:true});await writeFile(temporary,JSON.stringify(config,null,2));await rename(temporary,destination);}
  catch(error){return {applied:false,error:error.message};}
  return {applied:true,rotation_degrees:config.rotation_degrees,path:destination};
}

export function validateServoResponse(result) {
  const header = result?.data?.header;
  const code = header?.header?.code;
  const value = header?.status?.value;
  const reason = header?.status?.reason;
  if (code !== 0 || ![1,400].includes(value) || reason !== 0) {
    throw new Error(`摄像头舵机回执未通过（code=${code}, status=${value}, reason=${reason}）；不重发。`);
  }
  return value;
}

export function createHeadCameraController(rpc=callRobotService,pause=delay,updateVideo=setLocalCameraOrientation,signal,callNative=nativeServo,{requireSceneConfirmation=true}={}) {
  return async function align({target,scene_clear,plan=false,prepare_transform=false,defer_video=false,robotIdentity}) {
    if (!Object.hasOwn(cameraServoPositions,target)) throw new Error('摄像头目标形态只支持 biped 或 quadruped。');
    if (!plan && requireSceneConfirmation && scene_clear !== true) throw new Error('请确认机器人站稳、头部转动范围无遮挡且无人触碰。');
    const identity = robotIdentity??(await rpc('GetRobotState')).data;
    if (identity?.series !== 'T1' || identity?.sn !== expectedSerial) throw new Error('机器人身份不匹配，未发送摄像头动作。');
    // Both installed SetServo.srv definitions specify quadruped 0°, biped 90°,
    // and 100–1000 steps/s at 0.225° per step. Versions are not an access gate.
    const before = (await rpc('GetMcAction')).data?.info;
    const permitted = prepare_transform && target==='quadruped' ? ['BIPED_LOCOMOTION_WBC'] : stableModes[target];
    if (prepare_transform && target!=='quadruped') throw new Error('仅支持四足变形前收回摄像头。');
    if (before?.status?.value !== 100 || !permitted.includes(before.action_desc)) {
      throw new Error('机器人尚未处于对应形态的稳定模式，未发送摄像头动作。');
    }
    const base = {target,position_degrees:cameraServoPositions[target],speed_steps_per_second:cameraServoSpeed,
      robot_motion_requests_sent:0,physical_position_confirmed:false,reported_state:before};
    if (plan) return {...base,mode:'plan',servo_requests_sent:0};
    if(signal?.aborted)throw new Error('任务已取消，未发送摄像头舵机指令。');
    // Both known SetServo definitions use the same ROS service. Its real
    // availability is checked before submission by the native client.
    const response = await callNative({target,prepare_transform,source_action:before.action_desc},signal);
    const serviceStatus = validateServoResponse(response);
    // This firmware's ServoStatus.msg explicitly lacks physical position feedback.
    // Wait the maximum 90-degree travel time + settling, then check body state.
    await pause(Math.ceil(90/(cameraServoSpeed*0.225)*1000)+600);
    const after = (await rpc('GetMcAction')).data?.info;
    if (after?.action_desc !== before.action_desc || after?.status?.value !== 100) {
      throw new Error('摄像头指令已受理，但身体状态发生变化；停止后续操作，不重发。');
    }
    // A pre-transform camera stow must not switch the video orientation while
    // the body is still biped. The transform controller commits it on success.
    const local_video_orientation = prepare_transform || defer_video
      ? {applied:false,deferred:true}
      : await updateVideo(target);
    return {...base,mode:'align',accepted:true,servo_requests_sent:1,service_status:serviceStatus,
      response:response.data,reported_state:after,visual_verification_required:true,local_video_orientation,
      message:'摄像头舵机指令已受理。没有真实角度反馈，请读取最新画面或由现场确认方向。'};
  };
}

export const alignHeadCamera = createHeadCameraController();
