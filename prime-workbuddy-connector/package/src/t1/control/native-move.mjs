import {callRobotService,currentFirmware,expectedSerial} from '../../q1/robot-rpc.mjs';
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const directions={forward:0,backward:1,left:2,right:3};

// Verified against the installed task_engine/bin/scripts/call_play_move.sh and
// PlayMove.srv. Distance is metres; speed and turning semantics are not inferred.
export function createNativeMoveController(rpc=callRobotService,pause=delay,now=Date.now){
  async function check(options){
    if(!Object.hasOwn(directions,options.direction))throw new Error('原生距离移动仅支持前后左右，不支持旋转。');
    if(!Number.isFinite(options.distance_meters)||options.distance_meters<0.05||options.distance_meters>0.2)throw new Error('单次距离须为0.05～0.2米，不得拆分连续指令绕过边界。');
    const robot=(await rpc('GetRobotState')).data;
    if(robot?.series!=='T1'||robot.sn!==expectedSerial)throw new Error('机器人身份不匹配。');
    const info=(await rpc('GetMcAction')).data?.info;
    if(info?.action_desc!=='QUADRUPED_LOCOMOTION_DEFAULT'||info.status?.value!==100)throw new Error('需要稳定四足默认行走RUNNING；不自动改变形态或解除保护。');
    return {mode:'check',firmware:robot.software_version,reported_state:info,direction:options.direction,distance_meters:options.distance_meters,service:'PlayMove',speed_controlled_by:'native_firmware',robot_control_requests_sent:0};
  }
  async function run(options,signal){
    if(options.scene_clear!==true)throw new Error('请确认平整地面、路径无人无障碍、现场可急停，且其他控制端未同时发送运动。');
    const checked=await check(options);
    if(signal?.aborted)throw new Error('任务已取消，未发送移动。');
    const payload={header:{header:{stamp:{sec:0,nanosec:0}}},direction:directions[options.direction],step:0,distance:options.distance_meters,angle:0};
    const result={...checked,mode:'execute',accepted:false,completed:false,physical_distance_verified:false,physical_stop_confirmed:false};
    let submitted=false,failure;
    try{
      submitted=true;
      result.robot_control_requests_sent++;
      const receipt=await rpc('PlayMove',payload);
      if(receipt.data?.success!==true){submitted=false;throw new Error('原生移动被拒绝，不重发。');}
      result.accepted=true;
      const end=now()+2500;
      while(now()<end&&!signal?.aborted){
        await pause(200);
        const info=(await rpc('GetMcAction')).data?.info;
        result.reported_state=info;
        if(info?.action_desc!==checked.reported_state.action_desc||info.status?.value!==100)throw new Error('运动模式发生变化，停止本次移动；不追加恢复动作。');
      }
    }catch(error){failure=error;}
    finally{
      if(submitted){
        // One native stop after our bounded request, including uncertain receipt.
        // This is not a hardware emergency stop and is never retried automatically.
        try{
          result.robot_control_requests_sent++;
          const stop=await rpc('PlayMove',{...payload,direction:255,distance:0});
          result.stop_accepted=stop.data?.success===true;
          if(!result.stop_accepted)throw new Error('原生停止未确认，请现场核对并按需急停。');
        }catch(error){result.stop_error=error.message;failure ||= error;}
      }
    }
    result.interrupted=Boolean(signal?.aborted);
    result.completed=!failure&&result.accepted&&result.stop_accepted;
    result.message='原生距离移动和停止分别受理；实际距离、是否静止需现场核对。速度由固件决定；不要同时使用其他运动控制端。';
    if(failure)result.error=failure.message;
    return result;
  }
  return {check,run};
}
export const nativeMove=createNativeMoveController();
