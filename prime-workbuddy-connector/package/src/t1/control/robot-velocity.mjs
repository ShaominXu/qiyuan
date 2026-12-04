import { connectAsync } from 'mqtt';
import {robotEndpoint} from '../../q1/ssh-transport.mjs';
import { randomUUID } from 'node:crypto';
import { performance } from 'node:perf_hooks';
import { host, callRobotService, legacyFirmware,expectedSerial } from '../../q1/robot-rpc.mjs';

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const channel = '/channel/app_mc_locomotion_velocity/pb%3Ainterface.AppMcLocomotionVelocityChannel';
const zero = { forward_velocity: 0, lateral_velocity: 0, angular_velocity: 0, pitch_velocity: 0, level: 0 };
let activeJob;

export function controlProfile(control_mode = 'normal') {
  if (!['normal', 'takeover_interaction'].includes(control_mode)) throw new Error('控制模式必须为 normal 或 takeover_interaction。');
  return { control_mode, priority: control_mode === 'takeover_interaction' ? 81 : 30, timeout: 1000 };
}

function checkTakeoverTarget(result) {
  const input = result.data?.input_source;
  if (input?.name !== 'interaction' || input.priority !== 80) throw new Error(`主动接管只用于回报 interaction、优先级 80 的已核对场景；当前回报 ${input?.name || '未知'}、优先级 ${input?.priority ?? '未知'}，未发送非零速度。请用普通模式或查询控制端。`);
}

export function velocityFor(direction, speed) {
  if (!Number.isFinite(speed) || speed < 0.25 || speed > 0.5) throw new Error('速度必须在 0.25～0.5 之间。');
  const field = { forward: 'forward_velocity', backward: 'forward_velocity', left: 'lateral_velocity', right: 'lateral_velocity', turn_left: 'angular_velocity', turn_right: 'angular_velocity' }[direction];
  if (!field) throw new Error('不支持该移动方向。');
  return { ...zero, [field]: ['backward', 'right', 'turn_right'].includes(direction) ? -speed : speed };
}

export function encodeVelocity(source, velocity) {
  // AimRT MQTT channel envelope: 1 byte type length, "json", 1 byte context count.
  return Buffer.concat([Buffer.from([4]), Buffer.from('json'), Buffer.from([0]), Buffer.from(JSON.stringify({ source, ...velocity }))]);
}

function taskOk(result, operation) {
  const value = result.data?.response?.state?.value;
  if (value !== 0) throw new Error(`${operation}失败，业务状态 ${value}；不自动重试。`);
}

export async function moveRobot({ direction, speed = 0.3, duration_seconds = 1, scene_clear, control_mode = 'normal' }, signal, dependencies = {}) {
  return runVelocity({direction, speed, duration_seconds, scene_clear, control_mode}, signal, dependencies, 3);
}

// A separate bounded rotation API for the raised-hand choreography. The existing
// moveRobot API retains its 3-second limit; translation is never enabled here.
export async function rotateRobot({direction = 'turn_left', speed = 0.3, duration_seconds = 30, scene_clear, control_mode = 'normal'}, signal, dependencies = {}) {
  if (!['turn_left', 'turn_right'].includes(direction)) throw new Error('旋转接口只接受 turn_left 或 turn_right，不支持平移。');
  return runVelocity({direction, speed, duration_seconds, scene_clear, control_mode}, signal, dependencies, 30);
}

async function runVelocity({direction, speed, duration_seconds, scene_clear, control_mode}, signal, dependencies, durationLimit) {
  const rpc = dependencies.rpc || callRobotService;
  const connect = dependencies.connect || connectAsync;
  const onTick = dependencies.onTick;
  if (onTick !== undefined && typeof onTick !== 'function') throw new Error('onTick 必须为函数。');
  if (scene_clear !== true) throw new Error('请确认地面平整、完整移动路径无障碍且无人靠近。');
  if (!Number.isFinite(duration_seconds) || duration_seconds < 0.5 || duration_seconds > durationLimit) throw new Error(`单次${durationLimit === 3 ? '移动' : '旋转'}时间必须为 0.5～${durationLimit} 秒。`);
  const velocity = velocityFor(direction, speed);
  const profile = controlProfile(control_mode);
  if (signal?.aborted) throw new Error('移动请求已取消。');
  const identity = await rpc('GetRobotState');
  if (identity.data?.series !== 'T1' || identity.data?.sn !== expectedSerial) throw new Error('机器人身份不匹配，未发送速度。');
  const checkMode = async () => {
    const result = await rpc('GetMcAction');
    if (!['QUADRUPED_LOCOMOTION_DEFAULT', 'BIPED_LOCOMOTION_WBC'].includes(result.data?.info?.action_desc) || result.data?.info?.status?.value !== 100) throw new Error('需要先进入四足默认行走或双足 WBC RUNNING；移动工具不自动改变姿态。');
    return result.data.info;
  };
  const initial = await checkMode();
  const arbitrationProbe = (await rpc('GetCurrentInputSource')).data;
  if (arbitrationProbe?.available === false || typeof arbitrationProbe?.input_source?.name !== 'string' || !Number.isFinite(arbitrationProbe?.input_source?.priority))
    throw new Error('控制来源查询接口不可用或回执不完整，无法监测速度控制权；未发送速度。可单独检查原生距离移动接口。');
  if (control_mode === 'takeover_interaction') checkTakeoverTarget(await rpc('GetCurrentInputSource'));
  if(signal?.aborted)throw new Error('移动请求已取消，未注册速度来源。');
  const source = `workbuddy_t1_${randomUUID().slice(0, 8)}`;
  let client, ticker, registered = false, current = zero, fault, interrupted = false, closing = false;
  const job = { cancel() { interrupted = true; current = zero; } };
  const cancel = () => job.cancel();
  let sent = 0, nonzeroSent = 0, ownershipVerified = false;
  const publish = () => {
    if (!client?.connected) { fault ||= new Error('速度通道已断开，停止发送移动指令。'); current = zero; return; }
    const packetVelocity = current;
    client.publish(channel, encodeVelocity(source, packetVelocity), { qos: 0, retain: false }, error => {
      if (error) { fault ||= error; current = zero; }
    });
    sent++;
    if (Object.values(packetVelocity).some(value => value !== 0)) nonzeroSent++;
  };
  let result, failure, cleanupError, sourceReleased = false, endingZeroPackets = 0;
  try {
    const endpoint=await (dependencies.endpoint||robotEndpoint)(1883);
    client = await connect(`mqtt://${endpoint.host}:${endpoint.port}`, { protocolVersion: 5, clientId: `wb_t1_${randomUUID().slice(0, 12)}`, clean: true, connectTimeout: 5000, reconnectPeriod: 0, queueQoSZero: false, keepalive: 10 });
    client.on('error', error => { fault ||= error; current = zero; });
    client.on('close', () => { if (!closing) { fault ||= new Error('MQTT 连接关闭。'); current = zero; } });
    if(signal?.aborted)throw new Error('移动请求已取消，未注册速度来源。');
    const registration = await rpc('SetMcInputSource', { request: {}, action: { value: 1001 }, input_source: { name: source, priority: profile.priority, timeout: profile.timeout } });
    taskOk(registration, '注册独立 WorkBuddy 输入源');
    registered = true;
    activeJob = job;
    signal?.addEventListener('abort', cancel, { once: true });
    publish();
    ticker = setInterval(publish, 20);
    // Preparation only: this firmware ignores another source's all-zero packets.
    // GetCurrentInputSource also keeps the previous name after its traffic expires.
    await delay(400);
    const fresh = await checkMode();
    if (fresh.action_desc !== initial.action_desc) throw new Error('准备期间运动模式改变，未发送非零速度。');
    if (control_mode === 'takeover_interaction' && !interrupted && !signal?.aborted) checkTakeoverTarget(await rpc('GetCurrentInputSource'));
    if (fault) throw fault;
    if (!interrupted && !signal?.aborted) {
      const started = performance.now();
      let acquisitionExpired = false;
      // Native arbitration accepts/rejects the requested movement. Ordinary mode
      // uses 30. Explicit takeover_interaction mode uses a temporary independent 81;
      // it never edits/disables built-in sources or changes protective motion states.
      // Both timers stop positive packets independently of stalled RPC responses.
      const stopTimer = setTimeout(() => { current = zero; }, duration_seconds * 1000);
      const acquisitionTimer = setTimeout(() => { acquisitionExpired = true; current = zero; }, 350);
      current = velocity;
      publish();
      try {
        await delay(60);
        if (!interrupted && !signal?.aborted) {
          const arbitration = await rpc('GetCurrentInputSource');
          if (fault) throw fault;
          if (acquisitionExpired || arbitration.data?.input_source?.name !== source) {
            throw new Error(`未确认 WorkBuddy 控制权（回报来源：${arbitration.data?.input_source?.name || '未知'}）。已发送限时非零速度请求，不能确认请求被接受或实际位移；已停止后续移动，不自动重试。`);
          }
          ownershipVerified = true;
          clearTimeout(acquisitionTimer);
        }
        let nextCheck = started + 400;
        while (!interrupted && !signal?.aborted && performance.now() - started < duration_seconds * 1000) {
          if (fault) throw fault;
          if (performance.now() >= nextCheck) {
            const [mode, owner] = await Promise.all([checkMode(), rpc('GetCurrentInputSource')]);
            if (mode.action_desc !== initial.action_desc || owner.data?.input_source?.name !== source) throw new Error('运动模式改变或失去 WorkBuddy 控制权，结束本次速度控制。非零速度请求曾发出，实际位移未测量；不自动重试。');
            const elapsed_seconds = (performance.now() - started) / 1000;
            if (onTick && !interrupted && !signal?.aborted && elapsed_seconds < duration_seconds) {
              // A choreography hook runs only after fresh mode/ownership checks.
              // MQTT publishing and the hard stop timer remain independent of
              // awaited RPCs, so an arm request cannot extend positive velocity.
              await onTick({elapsed_seconds,remaining_seconds:duration_seconds-elapsed_seconds,
                ownership_verified:ownershipVerified});
            }
            nextCheck = performance.now() + 400;
          }
          await delay(20);
        }
      } finally { clearTimeout(stopTimer); clearTimeout(acquisitionTimer); current = zero; }
    }
    result = { completed: true, interrupted: interrupted || Boolean(signal?.aborted), direction, speed, requested_duration_seconds: duration_seconds, source, ...profile, input_source_ownership_verified: ownershipVerified, nonzero_velocity_requests_sent: nonzeroSent, ownership_verification_deadline_ms: 350, positive_velocity_duration_limit_seconds: duration_seconds, message: '限时速度发送流程已结束，未测量实际位移。' };
  } catch (error) {
    failure = nonzeroSent ? new Error(`${error.message} 本次非零速度请求曾发出，实际位移未测量；请查询状态，不自动重试。`) : error;
  } finally {
    current = zero;
    clearInterval(ticker);
    signal?.removeEventListener('abort', cancel);
    if (client?.connected) {
      const before = sent;
      for (let i = 0; i < 10; i++) { publish(); await delay(20); }
      endingZeroPackets = sent - before;
    }
    if (registered) {
      try {
        taskOk(await rpc('SetMcInputSource', { request: {}, action: { value: 1003 }, input_source: { name: source } }), '释放 WorkBuddy 输入源');
        sourceReleased = true;
      } catch (error) { cleanupError = error; }
    }
    if (activeJob === job) activeJob = undefined;
    closing = true;
    try { await client?.endAsync(true); } catch (error) { cleanupError ||= error; }
  }
  const cleanup = {messages_sent:sent,nonzero_velocity_requests_sent:nonzeroSent,
    input_source_ownership_verified:ownershipVerified,zero_velocity_sent_at_end:endingZeroPackets>0,
    ending_zero_packets_sent:endingZeroPackets,input_source_released:sourceReleased,
    physical_stop_confirmed:false,...(cleanupError ? {cleanup_error:cleanupError.message} : {})};
  failure ||= fault ? new Error(`${fault.message} 已尝试发送零速度并释放输入源；请查询状态。`) : undefined;
  failure ||= cleanupError ? new Error(`零速度发送已结束，但 ${cleanupError.message}`) : undefined;
  if (failure) { failure.rotation_cleanup = cleanup; throw failure; }
  return {...result,...cleanup};
}

export function stopRobotMovement() {
  const running = Boolean(activeJob);
  activeJob?.cancel();
  return { stop_requested: running, message: running ? '已请求结束当前 WorkBuddy 速度流；移动工具会发送零速度并释放输入源。' : '当前 CLI 进程没有正在执行的 WorkBuddy 移动。此工具只停止本连接器的速度流，不是硬件急停。' };
}

export async function verifyVelocityTransport(dependencies = {}) {
  const endpoint=await (dependencies.endpoint||robotEndpoint)(1883);
  const client = await connectAsync(`mqtt://${endpoint.host}:${endpoint.port}`, { protocolVersion: 5, clientId: `wb_verify_${randomUUID().slice(0, 8)}`, connectTimeout: 5000, reconnectPeriod: 0, clean: true });
  try {
    await client.subscribeAsync(channel, { qos: 0 });
    return { mqtt_connected: true, topic: channel, subscribed: true, control_packets_published: 0 };
  } finally { await client.endAsync(true); }
}
