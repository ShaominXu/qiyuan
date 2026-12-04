import {z} from 'zod';
import {runComponent} from '../media-tools.mjs';
import {getCameraFrames} from './robot-camera.mjs';
const scene=z.boolean().default(false).describe('兼容旧参数；Q1 不再要求 scene_clear=true 才能提交请求。');
const actions=['wave_hand','handshake','waving','happy_emotion','heart_gesture','cheer_up','stretch','hug','reject','lie_down','stand_up','dance_a','dance_b','dance_c','fist_bump_left','fold_pose','lie_face_down'];
const emotions=['calm','cool','happy','curious','confused','naughty','admire','coquettish','sleepy','wink','close_eyes','look_around'];
export function registerControlTools(registry){
 const register=(suffix,title,description,inputSchema,operation,readOnly=false)=>registry.registerTool('qiyuan_q1_'+suffix,
  {title,description,inputSchema,annotations:{readOnlyHint:readOnly,destructiveHint:!readOnly,idempotentHint:readOnly,openWorldHint:false}},
  (args,extra)=>runComponent('native',[operation],{input:args,signal:extra.signal}));
 register('list_native_actions','查询 Q1 原厂动作库','只读列出实机动作、连接器开放动作与点阵表情；原生动作库列出不代表每项均已实测。',{},'list',true);
 register('motion_task_status','查询 Q1 动作状态','返回原厂状态和最近一次请求回执。记录不阻止后续请求，受理不代表实体完成。',{},'status',true);
 register('native_action','执行 Q1 原厂人形动作','用户发起动作请求后提交原厂 App 同一入口，保留原厂仲裁。收纳 fold_pose、趴下 lie_face_down、仰躺 lie_down、起身 stand_up；姿态动作不能软件打断，遵守原厂保护条件。无需处理上次确认记录，结果未知不自动重试。',
  {action:z.enum(actions),scene_clear:scene,wait_for_completion:z.boolean().default(false).describe('true 时自动等待本次原厂动画播放器结束；batch 搭配语音时自动开启，无需人工确认。')},'action');
 register('turn','Q1 原生转向或转圈','left/right 为原厂一步约30度转向；half_turn/full_turn 为原厂约半圈/一圈，实际角度受地面与步态影响。只在标准/室内模式执行，新请求无需人工确认上一动作。',
  {turn:z.enum(['left','right','half_turn','full_turn']),scene_clear:scene},'turn');
 register('move_distance','Q1 原生短移','原厂距离控制，单次 0.05～0.2 米，保留里程计与控制源仲裁；新请求无需人工确认上一动作。',
  {direction:z.enum(['forward','backward','left','right']),distance_m:z.number().min(.05).max(.2),scene_clear:scene},'move');
 register('stop_motion','请求停止 Q1 当前动作','根据本机最近请求发送原厂 STOP_WALK 或 interrupt。原厂接口没有跨控制端任务ID，可能影响后来接管的当前动作。不能停止不可打断姿态动作，不是硬件急停。',{},'stop');
 register('confirm_motion_finished','清理旧版 Q1 动作确认记录','仅保留旧版兼容用途；新请求不创建待确认记录，也无需调用此工具。用户主动要求清理旧记录且已确认结束稳定时可用，不下发动作。',
  {task_id:z.string().uuid(),observed_stable:z.boolean().default(false)},'confirm');
 register('show_emotion','显示 Q1 原生点阵表情','调用固件原生表情入口，播放一次；受理不等于实物确认。', {emotion:z.enum(emotions)},'emotion');
 register('screen_check','检查 Q1 点阵屏','只读检查身份和原生点阵设备，Q1 不支持本包 T1 的 MP4 图片屏。',{},'screen_check',true);
 register('set_volume','设置 Q1 音量','只在用户指定或授权音量后设置 0～100；需要临时测试时记录并恢复原音量。',{volume:z.number().int().min(0).max(100)},'volume');
 registry.registerTool('qiyuan_q1_get_camera_frame',{title:'读取 Q1 当前画面',description:'先启动本地视频，读取新鲜摄像头图片；不作为身体动作授权。',inputSchema:{sample_count:z.number().int().min(1).max(3).default(1),interval_seconds:z.number().min(.5).max(3).default(1)},annotations:{readOnlyHint:true}},(args,extra)=>getCameraFrames(args,extra.signal));
}
