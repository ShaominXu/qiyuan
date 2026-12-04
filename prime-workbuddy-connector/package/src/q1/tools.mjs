import {getRobotInfo,getNetworkState} from './robot-rpc.mjs';
import {createRegistry,registerSpeechTools} from './registry.mjs';
import {registerControlTools} from './control/tools.mjs';
import {registerMediaTools} from './media-tools.mjs';

export function createToolRegistry(){
  const {tools,registry}=createRegistry();

  registerControlTools(registry);
  registerMediaTools(registry);

  for(const [name,title,description,query] of [
    ['qiyuan_q1_demo_get_robot_state','查询机器人信息','查询 Q1 型号、名称、序列号和固件，核对配置中的机器人身份。',getRobotInfo],
    ['qiyuan_q1_demo_get_network_state','查询机器人网络','核对机器人身份并查询网络接口状态，过滤口令等敏感字段。',getNetworkState]
  ]){
    registry.registerTool(name,{title,description,inputSchema:{},
      annotations:{readOnlyHint:true,destructiveHint:false,idempotentHint:true,openWorldHint:false}},(args,extra)=>query(extra.signal));
  }

  registerSpeechTools(registry,'qiyuan_q1_');
  return tools;
}
