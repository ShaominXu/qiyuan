import {callRobotService,legacyFirmware,currentFirmware,host,expectedSerial} from '../../q1/robot-rpc.mjs';
import {moveRobot,velocityFor,controlProfile,verifyVelocityTransport} from './robot-velocity.mjs';
import {withMotionLock,validateActionResponse} from './robot-motion.mjs';

export { moveRobot, verifyVelocityTransport, withMotionLock };
export const serial = expectedSerial;
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const quadStart = ['QUADRUPED_STAND_DEFAULT', 'QUADRUPED_LOCOMOTION_DEFAULT', 'QUADRUPED_LOCOMOTION_STEP'];
const code = { QUADRUPED_LOCOMOTION_STEP: 121, QUADRUPED_LOCOMOTION_DANCE: 109, QUADRUPED_STAND_DEFAULT: 101, QUADRUPED_LOCOMOTION_DEFAULT: 102, BIPED_LOCOMOTION_WBC: 300, BIPED_LOCOMOTION_WBCDANCE: 305 };

export function validateMove(options) {
  velocityFor(options.direction, options.speed ?? 0.3);
  controlProfile(options.control_mode);
  if (!Number.isFinite(options.duration_seconds) || options.duration_seconds < 0.5 || options.duration_seconds > 3) throw new Error('移动时长须为 0.5～3 秒。');
}
export function validateDance(options) {
  if (!Number.isFinite(options.duration_seconds) || options.duration_seconds < 5 || options.duration_seconds > 30) throw new Error('舞蹈时长须为 5～30 秒。');
}
export function dancePlan(info) {
  if (info?.status?.value !== 100) throw new Error('机器人尚未处于 RUNNING，未发送动作。');
  if (quadStart.includes(info.action_desc)) return { form: 'quadruped', dance: 'QUADRUPED_LOCOMOTION_DANCE', return_state: 'QUADRUPED_LOCOMOTION_DEFAULT', route: info.action_desc === 'QUADRUPED_LOCOMOTION_STEP' ? [109] : [121, 109] };
  if (info.action_desc === 'BIPED_LOCOMOTION_WBC') return { form: 'biped', dance: 'BIPED_LOCOMOTION_WBCDANCE', return_state: 'BIPED_LOCOMOTION_WBC', route: [305] };
  throw new Error(`当前 ${info.action_desc} 不是已核对的舞蹈起始状态；不会自动变形或解除保护。`);
}
export function createDanceController(rpc = callRobotService, pause = delay, now = Date.now) {
  async function identity() {
    const r = await rpc('GetRobotState');
    if (r.data?.series !== 'T1' || r.data?.sn !== serial) throw new Error('机器人身份不匹配。');
    return r.data;
  }
  async function state() {
    const r = await rpc('GetMcAction');
    if (typeof r.data?.info?.action_desc !== 'string') throw new Error('无法解析运动状态。');
    return r.data.info;
  }
  async function send(name) {
    const r = await rpc('SetMcAction', { header: {}, source: 'sdk_rpc', command: { action: { value: code[name] }, action_desc: name } });
    validateActionResponse(r);
    return r.data?.response?.task_id;
  }
  async function wait(target, allowed, limit = 30000) {
    const end = now() + limit;
    while (now() < end) {
      const s = await state();
      if (s.action_desc === target && s.status?.value === 100) return s;
      if (!allowed.includes(s.action_desc)) throw new Error(`动作被外部控制或保护状态打断：${s.action_desc}。停止后续下发。`);
      await pause(250);
    }
    throw new Error(`等待 ${target} 超时；不重复请求，请查询机器人状态。`);
  }
  async function check() {
    const robot=await identity();
    const info = await state();
    return { host, serial, reported_state: info, ...dancePlan(info), robot_control_requests_sent: 0 };
  }
  async function run(options, signal) {
    validateDance(options);
    if (options.scene_clear !== true) throw new Error('请确认平整地面、舞蹈和旋转范围无障碍且无人靠近。');
    const robot=await identity();
    let current = await state();
    const plan = dancePlan(current);
    const steps = [];
    const result = { accepted: false, dance_observed: false, completed: false, interrupted: false, form: plan.form, requested_duration_seconds: options.duration_seconds, steps };
    if (signal?.aborted) return { ...result, interrupted: true, reported_state: current };
    if (plan.form === 'quadruped') {
      if (current.action_desc !== 'QUADRUPED_LOCOMOTION_STEP') {
        const fresh = await state();
        if (fresh.action_desc !== current.action_desc || fresh.status?.value !== 100) throw new Error('动作前状态已改变，未发送舞蹈。');
        if (signal?.aborted) return { ...result, interrupted: true, reported_state: fresh };
        steps.push({ requested: 'QUADRUPED_LOCOMOTION_STEP', task_id: await send('QUADRUPED_LOCOMOTION_STEP') });
        current = await wait('QUADRUPED_LOCOMOTION_STEP', [current.action_desc, 'QUADRUPED_LOCOMOTION_STEP']);
      }
      // This firmware does not report switch_ready. SetMcAction still enforces ExitCheck.
      await pause(2000);
    }
    current = await state();
    const expected = plan.form === 'quadruped' ? 'QUADRUPED_LOCOMOTION_STEP' : 'BIPED_LOCOMOTION_WBC';
    if (current.action_desc !== expected || current.status?.value !== 100) throw new Error('舞蹈前状态已改变，停止后续下发。');
    if (signal?.aborted) {
      if (plan.form === 'quadruped') {
        steps.push({ requested: 'QUADRUPED_STAND_DEFAULT', task_id: await send('QUADRUPED_STAND_DEFAULT') });
        current = await wait('QUADRUPED_STAND_DEFAULT', [expected, 'QUADRUPED_STAND_DEFAULT']);
      }
      return { ...result, interrupted: true, reported_state: current };
    }
    steps.push({ requested: plan.dance, task_id: await send(plan.dance) });
    result.accepted = true;
    const entryDeadline = now() + 10000;
    let start;
    while (true) {
      current = await state();
      if (current.action_desc === plan.dance && current.status?.value === 100) {
        result.dance_observed = true;
        start ??= now();
        if (signal?.aborted || now() - start >= options.duration_seconds * 1000) {
          // Request the documented exit once, only while this job still observes its dance.
          steps.push({ requested: plan.return_state, task_id: await send(plan.return_state) });
          current = await wait(plan.return_state, [plan.dance, plan.return_state]);
          return { ...result, completed: true, interrupted: Boolean(signal?.aborted), end_reason: signal?.aborted ? 'stop_requested' : 'duration_reached', reported_state: current, message: '控制器已回报退出舞蹈并返回 RUNNING；实际动作由现场观察核对。' };
        }
      } else if (result.dance_observed && current.status?.value === 100 && [plan.return_state, ...(plan.form === 'quadruped' ? ['QUADRUPED_STAND_DEFAULT'] : [])].includes(current.action_desc)) {
        return { ...result, completed: true, end_reason: 'controller_returned', reported_state: current, message: '已观察到舞蹈模式，控制器随后回报返回状态。' };
      } else if (![expected, plan.dance].includes(current.action_desc)) {
        throw new Error(`舞蹈被外部控制或保护状态打断：${current.action_desc}。不下发退出或恢复动作。`);
      }
      if (!result.dance_observed && now() >= entryDeadline) throw new Error('请求已受理，但未确认进入舞蹈；不重复发送，请查询状态。');
      if (result.dance_observed && current.action_desc !== plan.dance) throw new Error('舞蹈返回了未预期的过渡状态，停止后续下发。');
      if (result.dance_observed && now() - start > (options.duration_seconds + 10) * 1000) throw new Error('舞蹈状态无法确认，未重复发送退出；请查询状态。');
      await pause(200);
    }
  }
  return { check, run };
}
export const dance = createDanceController();
export async function checkMove(options, rpc = callRobotService) {
  validateMove(options);
  const identity = await rpc('GetRobotState');
  if (identity.data?.series !== 'T1' || identity.data?.sn !== serial) throw new Error('机器人身份不匹配。');
  const [mode, owner] = await Promise.all([rpc('GetMcAction'), rpc('GetCurrentInputSource')]);
  const ready = ['QUADRUPED_LOCOMOTION_DEFAULT', 'BIPED_LOCOMOTION_WBC'].includes(mode.data?.info?.action_desc) && mode.data.info.status?.value === 100;
  const profile = controlProfile(options.control_mode);
  return { host, serial, ...options, ...profile, reported_state: mode.data?.info, input_source: owner.data?.input_source, mode_ready: ready, takeover_target_matches: owner.data?.input_source?.name === 'interaction' && owner.data.input_source.priority === 80, control_source_occupied: null, input_source_active: null, control_source_note: '来源名称可能在超时后保留；只读查询不能断定它正在持续占用。普通模式优先级 30；主动接管模式优先级 81，仅用于用户明确选择接管 interaction 的移动，也会压过优先级 80 的遥控移动。检查模式不注册或接管来源。', robot_control_requests_sent: 0 };
}
