import {runSshOperation} from '../../q1/ssh-transport.mjs';

export async function readMotionProfile(signal){
  const result=await runSshOperation('t1_motion_profile',{},signal);
  if(result?.available!==true||result.writes_sent!==0||result.source!=='active_mc_action_ruler'||
    !/^qd1_t\d+d\d+$/u.test(result.robot_name)||!result.transitions||
    typeof result.transitions!=='object'||Array.isArray(result.transitions)||
    !Object.values(result.transitions).every(targets=>Array.isArray(targets)&&targets.every(target=>typeof target==='string')))
    throw new Error(result?.reason||'未核对到活动 MC 切换规则，未发送动作。');
  return result;
}
