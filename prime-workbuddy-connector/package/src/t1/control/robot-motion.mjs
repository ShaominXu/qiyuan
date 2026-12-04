import { callRobotService,expectedSerial } from '../../q1/robot-rpc.mjs';
export {withMotionLock} from '../../q1/motion-lock.mjs';
import { createHeadCameraController, setLocalCameraOrientation } from './head-camera.mjs';
import {nativeTransform} from './native-transform.mjs';
import {readMotionProfile} from './motion-profile.mjs';

const serial = expectedSerial;
// Verified from this installed firmware's GetMcAction implementation: it writes
// action/value/status, but never writes source or switch_ready. Native SetMcAction
// still applies action_ruler and controller ExitCheck; those checks are unchanged.
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const codes = Object.freeze({
  QUADRUPED_TO_BIPED: 10, BIPED_TO_QUADRUPED: 20,
  QUADRUPED_STAND_DEFAULT: 101, QUADRUPED_LOCOMOTION_DEFAULT: 102,
  QUADRUPED_LOCOMOTION_TERRAIN: 103, QUADRUPED_LOCOMOTION_BIONIC: 104,
  QUADRUPED_GET_DOWN_DEFAULT: 110, QUADRUPED_SIT_DOWN_DEFAULT: 111,
  QUADRUPED_LOCOMOTION_RUN: 112, QUADRUPED_LOCOMOTION_STRETCH: 117,
  QUADRUPED_LOCOMOTION_STEP: 121, BIPED_STAND_DEFAULT: 201,
  BIPED_LOCOMOTION_DEFAULT: 202, BIPED_LOCOMOTION_TERRAIN: 203,
  BIPED_LOCOMOTION_RUN: 207, BIPED_LOCOMOTION_WBC: 300,
  BIPED_LOCOMOTION_ANIMATION: 301
});

// Restricted subset of the RUNNING robot's qd1_t2d0/action_ruler.yaml.
// This firmware requires STEP before normal quad -> biped transformation.
const graph = Object.freeze({
  QUADRUPED_STAND_DEFAULT: ['QUADRUPED_LOCOMOTION_DEFAULT', 'QUADRUPED_LOCOMOTION_STEP'],
  QUADRUPED_LOCOMOTION_DEFAULT: ['QUADRUPED_LOCOMOTION_STEP'],
  QUADRUPED_LOCOMOTION_TERRAIN: ['QUADRUPED_LOCOMOTION_STEP'],
  QUADRUPED_LOCOMOTION_RUN: ['QUADRUPED_LOCOMOTION_STEP'],
  QUADRUPED_LOCOMOTION_BIONIC: ['QUADRUPED_LOCOMOTION_DEFAULT'],
  QUADRUPED_LOCOMOTION_STRETCH: ['QUADRUPED_LOCOMOTION_DEFAULT', 'QUADRUPED_STAND_DEFAULT'],
  QUADRUPED_GET_DOWN_DEFAULT: ['QUADRUPED_SIT_DOWN_DEFAULT'],
  QUADRUPED_SIT_DOWN_DEFAULT: ['QUADRUPED_STAND_DEFAULT', 'QUADRUPED_GET_DOWN_DEFAULT'],
  QUADRUPED_LOCOMOTION_STEP: ['QUADRUPED_TO_BIPED', 'QUADRUPED_STAND_DEFAULT', 'QUADRUPED_GET_DOWN_DEFAULT', 'QUADRUPED_SIT_DOWN_DEFAULT'],
  BIPED_STAND_DEFAULT: ['BIPED_LOCOMOTION_WBC'],
  BIPED_LOCOMOTION_WBC: ['BIPED_TO_QUADRUPED'],
  BIPED_LOCOMOTION_ANIMATION: ['BIPED_LOCOMOTION_WBC'],
  BIPED_LOCOMOTION_DEFAULT: ['BIPED_LOCOMOTION_WBC'],
  BIPED_LOCOMOTION_TERRAIN: ['BIPED_LOCOMOTION_WBC'],
  BIPED_LOCOMOTION_RUN: ['BIPED_LOCOMOTION_WBC']
});
const automatic = { QUADRUPED_TO_BIPED: 'BIPED_LOCOMOTION_WBC', BIPED_TO_QUADRUPED: 'QUADRUPED_LOCOMOTION_DEFAULT' };
const errorCodes = {
  '-1001': '当前状态没有这条切换路径', '-1002': '当前动作未定义', '-1003': '目标动作未定义',
  '-1004': '当前姿态不满足变形条件', '-1005': '目标行为未定义', '-1006': '当前行为不允许切换',
  '-10001': '请求过于频繁', '-10002': '触发源缺失'
};

export function planRoute(start, target, profile) {
  if (start === target) return [];
  if(profile?.available!==true||!profile.transitions||profile.writes_sent!==0)
    throw new Error('未核对到活动 MC 切换规则，未发送动作。');
  // Keep the known ordinary-action subset. Active rules choose the edges;
  // common recovery/allow-all rules never expand this controller's scope.
  const allowedGraph={...graph,
    QUADRUPED_LOCOMOTION_DEFAULT:['QUADRUPED_TO_BIPED','QUADRUPED_LOCOMOTION_STEP'],
    QUADRUPED_LOCOMOTION_STEP:[...graph.QUADRUPED_LOCOMOTION_STEP,'QUADRUPED_LOCOMOTION_DEFAULT']};
  const selectedGraph=Object.fromEntries(Object.entries(allowedGraph).map(([source,commands])=>
    [source,commands.filter(command=>profile.transitions[source]?.includes(command)&&
      (!automatic[command]||profile.transitions[command]?.includes(automatic[command])))]));
  const queue = [{ state: start, route: [] }];
  const visited = new Set([start]);
  while (queue.length) {
    const { state, route } = queue.shift();
    for (const command of selectedGraph[state] || []) {
      const landing = automatic[command] || command;
      const next = [...route, { command, landing }];
      if (landing === target) return next;
      if (!visited.has(landing)) { visited.add(landing); queue.push({ state: landing, route: next }); }
    }
  }
  throw new Error(`没有已核对的安全切换路径：${start} → ${target}。不会自动解除急停或执行倒地恢复。`);
}

export function validateActionResponse(result) {
  const state = result.data?.response?.state?.value;
  if (state !== 1) throw new Error(`机器人拒绝动作：${errorCodes[String(state)] || '业务状态异常'}（${state}）。不重复发送。`);
}

export function createMotionController(rpc = callRobotService, pause = delay, updateVideo, signal, nativeServo, linkedTransform=nativeTransform, readProfile=readMotionProfile) {
  const alignCamera = createHeadCameraController(rpc, pause, updateVideo,signal,nativeServo,{requireSceneConfirmation:false});
  const updateOrientation = updateVideo || setLocalCameraOrientation;
  let robotIdentity;
  async function state() {
    const result = await rpc('GetMcAction');
    const info = result.data?.info;
    if (!info || typeof info.action_desc !== 'string') throw new Error('无法解析机器人运动状态。');
    return info;
  }
  async function waitFor(landing, previous, command, requireReady = false) {
    const deadline = Date.now() + 30000;
    let current;
    while (Date.now() < deadline) {
      current = await state();
      if (current.action_desc === landing && current.status?.value === 100 && (!requireReady || current.switch_ready === true)) return current;
      if (![landing, previous, command].includes(current.action_desc)) throw new Error(`动作被其他控制端或保护状态打断：${current.action_desc}。已停止下发后续指令。`);
      await pause(500);
    }
    throw new Error(`等待 ${landing}${requireReady ? ' 切换就绪' : ' RUNNING'} 超时；最后状态 ${JSON.stringify(current)}。不重复动作。`);
  }
  async function run(target, sceneClear, kind, withCamera = true) {
    if (kind !== 'transform' && sceneClear !== true) throw new Error('请先确认机器人在平整地面、动作范围无障碍且无人靠近。');
    if(signal?.aborted)throw new Error('任务已取消，未开始身体动作。');
    const identity = await rpc('GetRobotState');
    if (identity.data?.series !== 'T1' || identity.data?.sn !== serial) throw new Error('机器人身份与已配置的 T1 不匹配，未发送动作。');
    robotIdentity=identity.data;
    const readinessReported = false; // Both supported firmwares rely on native ExitCheck.
    let current = await state();
    if (current.status?.value !== 100) throw new Error(`机器人尚未处于 RUNNING：${current.action_desc}，未发送动作。`);
    if (!Object.hasOwn(graph, current.action_desc)) throw new Error(`当前模式 ${current.action_desc} 不在已核对的稳定起始状态中，未发送动作。`);
    const quad = current.action_desc.startsWith('QUADRUPED_');
    const biped = current.action_desc.startsWith('BIPED_');
    if (!quad && !biped) throw new Error(`当前为保护或未知状态 ${current.action_desc}，未发送动作。`);
    let destination;
    if (kind === 'transform') {
      if (!['biped', 'quadruped'].includes(target)) throw new Error('目标形态必须为 biped 或 quadruped。');
      if ((target === 'biped' && biped) || (target === 'quadruped' && quad)) return { completed: true, changed: false, reported_state: current, message: '机器人已经回报目标形态，未发送动作。' };
      destination = target === 'biped' ? 'BIPED_LOCOMOTION_WBC' : 'QUADRUPED_LOCOMOTION_DEFAULT';
    } else {
      if (!['stand', 'sit', 'lie_down'].includes(target)) throw new Error('不支持该姿态。');
      if (biped && target !== 'stand') throw new Error('坐下和趴下工具仅用于四足形态；请先明确请求变为四足。');
      destination = biped ? 'BIPED_LOCOMOTION_WBC' : ({ stand: 'QUADRUPED_STAND_DEFAULT', sit: 'QUADRUPED_SIT_DOWN_DEFAULT', lie_down: 'QUADRUPED_GET_DOWN_DEFAULT' })[target];
    }
    const route = planRoute(current.action_desc, destination,current.action_desc===destination?undefined:await readProfile(signal));
    const canLink = kind==='transform' && withCamera;
    const direct = canLink && route.length===1;
    // Multi-step routes still check support before changing the initial posture.
    // The direct native request checks capability before its sole submission.
    const linked = direct || (canLink && (await linkedTransform.check({target},signal)).available===true);
    const steps = [];
    let preparedCamera;
    for (const { command, landing } of route) {
      if(signal?.aborted)throw new Error('任务已取消，未发送后续身体动作；已受理动作需查询状态。');
      if(linked && ['QUADRUPED_TO_BIPED','BIPED_TO_QUADRUPED'].includes(command)){
        // Only the original stable source modes are admitted by the remote helper.
        // Native arbitration remains authoritative; rejection/uncertainty never
        // falls back to separate SetMcAction/SetServo commands.
        const result=await linkedTransform.run({target,scene_clear:sceneClear},signal);
        if(!(direct && result.ok===true && result.available===false && result.submitted===false)){
          if(result.completed!==true || result.body_completed!==true || result.head_camera?.servo_arrival_reported!==true)
            throw Object.assign(new Error('原生身体／摄像头完成证据不完整，不重发。'),{sequence_result:result});
          return {...result,changed:true,target,steps:[...steps,{requested:command,managed_by:'robot_native_task'}],
            synchronization:'native_linked',message:'原生任务联动完成，身体目标模式和舵机到位日志均已确认；现场效果待观察。'};
        }
      }
      if (current.action_desc === 'QUADRUPED_LOCOMOTION_STEP') {
        current = await waitFor(current.action_desc, current.action_desc, current.action_desc, readinessReported);
        await pause(2000);
      }
      // Fold the camera while stable in WBC before lowering into four-legged form.
      if(signal?.aborted)throw new Error('任务已取消，未发送后续身体或摄像头动作。');
      if (kind === 'transform' && withCamera && command === 'BIPED_TO_QUADRUPED') {
        preparedCamera = await alignCamera({target:'quadruped', scene_clear:sceneClear, prepare_transform:true,robotIdentity});
      }
      const fresh = await state();
      if (fresh.action_desc !== current.action_desc || fresh.status?.value !== 100) throw new Error('动作下发前机器人状态已改变，未发送后续动作。');
      if (readinessReported && fresh.action_desc === 'QUADRUPED_LOCOMOTION_STEP' && fresh.switch_ready !== true) throw new Error('踏步状态在下发前不再就绪，未发送后续动作。');
      if(signal?.aborted)throw new Error('任务已取消，未发送后续身体动作。');
      const result = await rpc('SetMcAction', { header: {}, source: 'sdk_rpc', command: { action: { value: codes[command] }, action_desc: command } });
      validateActionResponse(result);
      const before = current.action_desc;
      current = await waitFor(landing, before, command, landing === 'QUADRUPED_LOCOMOTION_STEP' && readinessReported);
      steps.push({ requested: command, task_id: result.data?.response?.task_id, reported: current });
      await pause(550);
    }
    return { completed: true, changed: route.length > 0, target, steps, synchronization:'sequential_compatibility', ...(preparedCamera ? {head_camera:preparedCamera} : {}), readiness_flag_supported: readinessReported, reported_state: current, message: '机器人控制器已回报目标模式 RUNNING；这是控制器状态，实际姿态由现场观察核对。' };
  }
  return {
    transform: async ({target,scene_clear,with_camera=true}) => {
      const body = await run(target,scene_clear,'transform',with_camera);
      if (!with_camera) return {...body,body_completed:true,head_camera:{skipped:true}};
      try {
        if(signal?.aborted)throw new Error('身体状态已确认，但任务已取消，未追加摄像头指令。');
        const camera = body.head_camera || await alignCamera({target,scene_clear,defer_video:true,robotIdentity});
        const local_video_orientation = await updateOrientation(target);
        const head_camera = {...camera,local_video_orientation};
        return {...body,completed:local_video_orientation.applied===true,body_completed:true,head_camera,
          ...(local_video_orientation.applied===true ? {} : {stage:'video_orientation'}),
          message:body.synchronization==='native_linked'?'原生变形联动已完成，身体终态和摄像头到位日志已确认，本机画面方向已同步。':'身体已回报目标模式 RUNNING，摄像头舵机指令已受理；请核对最新画面方向。'};
      } catch(error) {
        return {...body,completed:false,body_completed:true,stage:'head_camera',
          head_camera:{accepted:null,error:error.message,automatic_retry:false},
          message:'身体已是目标形态，但摄像头调整未确认；不重做变形，不重发摄像头指令。'};
      }
    },
    posture: ({ posture, scene_clear }) => run(posture, scene_clear, 'posture')
  };
}

export const motion = createMotionController();
