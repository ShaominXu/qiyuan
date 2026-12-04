import {z} from 'zod';
import {nativeMove} from './native-move.mjs';
import {getRobotInfo,callRobotService} from '../../q1/robot-rpc.mjs';
import {createMotionController,withMotionLock,planRoute} from './robot-motion.mjs';
import {moveRobot,stopRobotMovement} from './robot-velocity.mjs';
import {createHeadCameraController} from './head-camera.mjs';
import {getCameraFrames} from '../../q1/control/robot-camera.mjs';
import {dance,checkMove} from './dance.mjs';
import {sequence} from './sequence.mjs';
import {withLocalJob,localStatus,stopLocalJob,requestLocalStop} from './local-job.mjs';
import {nativeTransform} from './native-transform.mjs';
import {createNativeActionController} from './native-action.mjs';
import {readMotionProfile} from './motion-profile.mjs';

const queries=[
  ['qiyuan_get_robot_state','查询机器人身份','GetRobotState'],
  ['qiyuan_get_motion_state','查询运动状态','GetMcAction'],
  ['qiyuan_get_input_source','查询回报的速度控制来源','GetCurrentInputSource'],
  ['qiyuan_get_network_state','查询机器人网络','GetNetworkState'],
  ['qiyuan_get_wifi_state','查询机器人 Wi-Fi','GetWifiState'],
  ['qiyuan_get_runtime_model','查询硬件运行模式','GetRobotRuntimeModel'],
  ['qiyuan_get_volume','查询机器人音量','GetVolume']
];
export function registerControlTools(registry,dependencies={}){
  const rpc=dependencies.rpc||callRobotService;
  const identity=dependencies.identity||getRobotInfo;
  const readProfile=dependencies.readProfile||readMotionProfile;
  const job=dependencies.job||withLocalJob;
  const lock=dependencies.lock||withMotionLock;
  const actionController=dependencies.nativeAction||createNativeActionController({rpc,identity,serial:dependencies.serial});
  const controllerFor=signal=>dependencies.motion||createMotionController(rpc,undefined,dependencies.updateVideo,signal);
  const controlled=(kind,args,signal,action)=>{
    if(kind!=='transform'&&args.scene_clear!==true)throw new Error('请先确认本次现场平整、完整动作范围无遮挡且无人靠近。');
    return lock(()=>job(kind,action,{signal}));
  };
  const schemaScene=z.boolean().default(false).describe('用户明确确认本次现场条件；不可从画面自行推断。');
  const register=(name,title,description,inputSchema,handler,{readOnly=false,destructive=!readOnly}={})=>{
    registry.registerTool(name,{title,description,inputSchema,
      annotations:{readOnlyHint:readOnly,destructiveHint:destructive,idempotentHint:false,openWorldHint:false}},
    async(args,extra={})=>{try{
      const value=await handler(args,extra.signal);
      return value?.completed===false?{...value,ok:false}:value;
    }catch(error){
      return {ok:false,error:error.message,automatic_retry:false,
        ...(error.sequence_result?{result:error.sequence_result}:{}),
        ...(error.rotation_cleanup?{rotation_cleanup:error.rotation_cleanup}:{})};
    }});
  };

  register('qiyuan_native_action','执行 T1 原厂基础动作',
    '统一的原厂基础动作入口。当前接入左右挥手、右手握手、双手比心、喜悦挥动和讲话动作；各动作按 T1 SDK 预设 ID 调用 SetMcPresetMotion。需要用户确认动作范围无人且无遮挡（scene_clear=true）。仅支持稳定双足站立/WBC；从双足站立按 SDK 要求切至 WBC 并等待稳定，四足或未知状态拒绝。只在原厂动画播放器空闲时以 interrupt=false 提交；受理、完成状态按回执区分，未知结果不重发。',
    {action:z.enum(['wave_hand','wave_left_hand','handshake','heart_gesture','happy_emotion','talking_gesture']).default('wave_hand'),
      scene_clear:schemaScene,wait_for_completion:z.boolean().default(false).describe('true 时按本次 task_id 查询原厂播放器终态；软件完成回执不代表观察到实体动作。')},
    (args,signal)=>controlled('native_action',args,signal,jobSignal=>actionController.run(args,jobSignal)));

  for(const [name,title,service] of queries){
    register(name,title,'只读查询并先核对配置中的机器人身份。速度来源名称可能在超时后保留，不能据此断定正在占用；不返回密码。',{},
      async(args,signal)=>{
        const robot=await identity(signal);
        if(service==='GetRobotState')return robot;
        return {robot,...await rpc(service,{},signal)};
      },{readOnly:true});
  }
  register('qiyuan_get_camera_frame','获取当前摄像头图片',
    '先使用 qiyuan_video_start 准备本地视频。只读取新鲜 JPEG，返回 Base64 JPEG；1～3帧采样不等于持续观察，不用于自动授权动作。',
    {sample_count:z.number().int().min(1).max(3).default(1),interval_seconds:z.number().min(0.5).max(3).default(1)},
    (args,signal)=>(dependencies.camera||getCameraFrames)(args,signal),{readOnly:true});

  register('qiyuan_transform','普通双足或四足变形并调整摄像头',
    '普通双足／四足变形，无需人工确认现场安全；保留身份、稳定状态和原厂仲裁检查。不旋转、不空翻、不解除保护。with_camera=true时按实机配置探测原生身体／摄像头联动任务，支持则由机器人调度并等待身体终态和舵机到位日志，不重复发舵机。原生能力缺失时保留顺序兼容路径；已受理失败或拒绝绝不回退重发。完成后同步画面方向。客户端超时120000ms；原生变形不可软件中断，取消不反转已受理动作。',
    {target:z.enum(['biped','quadruped']),scene_clear:z.boolean().default(false).describe('兼容旧参数；变形无需人工确认现场安全，此值不影响提交。'),with_camera:z.boolean().default(true),
      check_only:z.boolean().default(false)},
    async(args,signal)=>{
      if(args.check_only){
        const robot=await identity(signal),info=(await rpc('GetMcAction',{},signal)).data?.info;
        if(info?.status?.value!==100)throw new Error('运动状态不满足执行条件。');
        const target=args.target==='biped'?'BIPED_LOCOMOTION_WBC':'QUADRUPED_LOCOMOTION_DEFAULT';
        const sameForm=(args.target==='biped'&&info.action_desc.startsWith('BIPED_'))||
          (args.target==='quadruped'&&info.action_desc.startsWith('QUADRUPED_'));
        const linkage=args.with_camera!==false && !sameForm
          ? await (dependencies.linkedTransform||nativeTransform).check({target:args.target},signal)
          : {available:false,reason:sameForm?'already_target_form':'not_requested'};
        return {mode:'check',robot,reported_state:info,route:sameForm?[]:planRoute(info.action_desc,target,await readProfile(signal)),
          synchronization:linkage.available?'native_linked':'sequential_compatibility',native_linkage:linkage,
          head_camera_plan:args.with_camera===false?{skipped:true}:{position_degrees:args.target==='biped'?90:0},
          robot_control_requests_sent:0};
      }
      return controlled('transform',args,signal,jobSignal=>controllerFor(jobSignal).transform(args));
    });
  register('qiyuan_set_posture','基本站立、四足坐下或趴下',
    '只执行已核对的基本姿态，不自动变形、不解除急停；坐下和趴下仅支持四足。控制器 RUNNING 回报不等于视觉确认。客户端动作超时设为120000ms。',
    {posture:z.enum(['stand','sit','lie_down']),scene_clear:schemaScene,check_only:z.boolean().default(false)},
    async(args,signal)=>{
      if(args.check_only){
        const robot=await identity(signal),info=(await rpc('GetMcAction',{},signal)).data?.info;
        if(info?.status?.value!==100)throw new Error('运动状态不满足执行条件。');
        const biped=info.action_desc.startsWith('BIPED_');
        if(biped&&args.posture!=='stand')throw new Error('坐下或趴下仅适用于四足形态。');
        const target=biped?'BIPED_LOCOMOTION_WBC':{
          stand:'QUADRUPED_STAND_DEFAULT',sit:'QUADRUPED_SIT_DOWN_DEFAULT',lie_down:'QUADRUPED_GET_DOWN_DEFAULT'}[args.posture];
        return {mode:'check',robot,reported_state:info,route:planRoute(info.action_desc,target,info.action_desc===target?undefined:await readProfile(signal)),robot_control_requests_sent:0};
      }
      return controlled('posture',args,signal,jobSignal=>controllerFor(jobSignal).posture(args));
    });
  register('qiyuan_move','限时前后移动、侧移或转向',
    '单次0.5～3秒，速度0.25～0.5；平移m/s、转向rad/s。normal优先级30；仅本次明确主动接管interaction时用takeover_interaction优先级81，会覆盖80遥控。不得拆分连续命令绕过时限。350ms未确认本来源即结束非零速度，结束归零并释放来源；实际距离未测量。',
    {direction:z.enum(['forward','backward','left','right','turn_left','turn_right']),
      speed:z.number().min(0.25).max(0.5).default(0.3),duration_seconds:z.number().min(0.5).max(3).default(1),
      control_mode:z.enum(['normal','takeover_interaction']).default('normal'),scene_clear:schemaScene,
      check_only:z.boolean().default(false)},
    (args,signal)=>args.check_only?(dependencies.checkMove||checkMove)(args,rpc):
      controlled('move',args,signal,jobSignal=>(dependencies.move||moveRobot)(args,jobSignal,{rpc})));
  register('qiyuan_move_distance','四足短距离移动',
    '通过已核对的PlayMove原生接口移动0.05～0.2米，并发送一次停止。仅支持稳定四足前后左右；速度由固件决定，距离不是实测值。不与其他运动控制端并用，不拆分连续命令绕过边界。',
    {direction:z.enum(['forward','backward','left','right']),distance_meters:z.number().min(0.05).max(0.2),scene_clear:schemaScene,check_only:z.boolean().default(false)},
    (args,signal)=>args.check_only?nativeMove.check(args):controlled('move',args,signal,jobSignal=>nativeMove.run(args,jobSignal)));
  register('qiyuan_align_head_camera','校正当前形态的摄像头',
    '只在对应稳定身体形态调整摄像头，双足90度、四足0度。需站稳、头部范围无遮挡且无人触碰。舵机只有受理状态，没有实际角度反馈；随后查看新画面。',
    {target:z.enum(['biped','quadruped']),scene_clear:schemaScene,check_only:z.boolean().default(false)},
    (args,signal)=>{
      const align=jobSignal=>dependencies.align||createHeadCameraController(rpc,undefined,dependencies.updateVideo,jobSignal);
      if(args.check_only)return align(signal)({...args,plan:true});
      return controlled('align_camera',args,signal,jobSignal=>{
        if(jobSignal.aborted)throw new Error('任务已取消，未发送摄像头指令。');
        return align(jobSignal)(args);
      });
    });
  register('qiyuan_dance','原生四足或双足舞蹈',
    '当前形态原生舞蹈5～30秒，不自行变形。check_only只查条件，执行需现场确认。只在仍观察到本次舞蹈时按已核对路径退出，外部控制/保护接管后不追加动作。长动作客户端超时120000ms。',
    {duration_seconds:z.number().min(5).max(30).default(20),check_only:z.boolean().default(false),scene_clear:schemaScene},
    (args,signal)=>{
      const controller=dependencies.dance||dance;
      return args.check_only?controller.check():controlled('dance',args,signal,jobSignal=>controller.run(args,jobSignal));
    });
  register('qiyuan_raise_hand_dance','先举臂、旋转30秒、再落臂',
    '先完成原生举臂，再保持举臂以本机接口上限0.5rad/s旋转30秒，确认归零/释放来源后落臂。不是硬件极限速度，不改扭矩和电源。check_only不发动作；prepare_biped允许按已验证路径准备双足。上肢归属不明不打断其他动画。客户端超时120000ms。',
    {hand:z.enum(['left','right']).default('right'),turn:z.enum(['left','right']).default('left'),
      prepare_biped:z.boolean().default(false),check_only:z.boolean().default(false),scene_clear:schemaScene},
    (args,signal)=>{
      const controller=dependencies.sequence||sequence;
      return args.check_only?controller.check(args):
        controlled('raise_hand_dance',args,signal,jobSignal=>controller.run(args,jobSignal));
    });
  register('qiyuan_motion_task_status','查询本机动作任务','读取本套件动作任务状态；不查询或改变其他控制端。无响应不能证明机器人已停止。',{},
    ()=>(dependencies.status||localStatus)(),{readOnly:true});
  const stop=async()=>{
    const velocity=(dependencies.stopVelocity||stopRobotMovement)();
    const requested=(dependencies.requestStop||requestLocalStop)();
    const task=await (dependencies.stopTask||stopLocalJob)('any');
    return {stop_requested:Boolean(velocity.stop_requested||requested.stop_requested||task.stop_requested),
      velocity,task,physical_stop_confirmed:false,
      message:'仅请求结束本套件任务。速度归零、释放来源、舞蹈退出或落臂由原任务回执确认；不是硬件急停。'};
  };
  for(const name of ['qiyuan_stop_motion'])
    register(name,'停止当前套件动作任务','可立即调用；同时请求取消本套件任务及归零速度流，不中断其他控制端，不替代硬件急停。',{},stop,
      {readOnly:false,destructive:false});
}
