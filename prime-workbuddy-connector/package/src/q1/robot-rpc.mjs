// Shared status and speech RPC, with additional T1 control services.
import http from 'node:http';
import {robotEndpoint} from './ssh-transport.mjs';
import {sessionOperation} from '../session/client.mjs';
import {isIP} from 'node:net';

export const host=(process.env.QIYUAN_ROBOT_HOST ?? '').trim();
export const port=Number(process.env.QIYUAN_ROBOT_RPC_PORT || 50091);
export const expectedSerial=(process.env.QIYUAN_EXPECTED_SERIAL ?? '').trim();
export const robotModel=process.env.QIYUAN_ROBOT_MODEL??'Q1';
const isT1=robotModel==='T1';
export const currentFirmware=isT1?'qy2501_2_v2d2-soc0-v1.0.0.1-R-202609272355':'qy2502_1_v2d0-soc0-v1.0.1.0-R-202610141130';
export const firmwarePolicy='no_version_gate';
export const legacyFirmware=isT1?'test-qy2501_1_v2d1-soc0-nano-v0.9.4.6.2-R-202608312105':currentFirmware;
const motionServices=['SetMcAction','SetMcPresetMotion','GetMotionList','GetMcPresetMotionState'];
const t1Services=['SetMcInputSource','SetServo','GetMcMotions','PlayMove'];

export function sanitize(value){
  if(Array.isArray(value))return value.map(sanitize);
  if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value)
    .filter(([key])=>!/password|token|secret|credential|private.?key|passphrase|^pwd$|^psk$/i.test(key))
    .map(([key,entry])=>[key,sanitize(entry)]));
  return value;
}

export async function callRobot(service,payload={},signal){
  if(service==='GetNetworkState'){
    try{return await rawCallRobot(service,payload,signal);}catch(error){
      if(error.rpcCode!==1007)throw error;
      return {available:true,scope:'wifi_only',source_service:'GetWifiState',ethernet_status:'unknown',wifi:await rawCallRobot('GetWifiState',{},signal),note:'固件未开放 GetNetworkState；仅返回真实 Wi-Fi 数据。'};
    }
  }
  if(service==='GetCurrentInputSource'){
    try{return await rawCallRobot(service,payload,signal);}catch(error){
      if(error.rpcCode!==1007)throw error;
      return {available:false,capability:'input_source_query',reason:'当前固件代理未开放此接口',input_source:null};
    }
  }
  return rawCallRobot(service,payload,signal);
}
export async function rawCallRobot(service,payload={},signal){
  if(!host)throw new Error('请先填写机器人 IP 并完成配置，没有默认 IP。');
  if(isIP(host)!==4)throw new Error('机器人地址必须是 IPv4。');
  if(!Number.isInteger(port)||port<1||port>65535)throw new Error('机器人端口无效。');
  if(!expectedSerial.trim())throw new Error('请配置待核对的机器人序列号。');
  if(!['GetRobotState','GetMcAction','GetCurrentInputSource','GetNetworkState','GetWifiState',
    'GetRobotRuntimeModel','GetVolume','GetMute','PlayTts',...motionServices,...(isT1?t1Services:[])].includes(service))
    throw new Error('本工具不支持该接口。');
  let response;
  if(process.env.PRIME_SESSION_MODE!=='legacy'){
    response=await sessionOperation('rpc',{service_type:service,payload},signal);
  }else{
  const endpoint=await robotEndpoint(50091);
  if(signal?.aborted)throw new Error('请求已取消，未提交机器人指令');
  const canonical=['GetRobotState','GetMcAction','GetCurrentInputSource','GetNetworkState','GetWifiState','GetRobotRuntimeModel','GetVolume','GetMute','GetMotionList','PlayMove'].includes(service);
  const body=JSON.stringify({service_name:canonical?'/aimdk_5Fmsgs/srv/'+service:service,service_type:service,data:JSON.stringify(payload)});
  response=await new Promise((resolve,reject)=>{
    const request=http.request({...endpoint,path:'/rpc/interface.ProductionTesterSrv/Call',method:'POST',signal,
      headers:{'Content-Type':'application/json','Content-Length':Buffer.byteLength(body),Timeout:service.startsWith('Get')?'20s':'5s'}},result=>{
      const chunks=[];let size=0;
      result.on('data',chunk=>{size+=chunk.length;if(size>1024*1024)request.destroy(new Error('机器人回执过大。'));else chunks.push(chunk);});
      result.on('error',reject);
      result.on('aborted',()=>reject(new Error('机器人回执中断。')));
      result.on('end',()=>{
        if(result.statusCode!==200){reject(new Error('机器人 HTTP 错误：'+result.statusCode));return;}
        try{resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')));}catch{reject(new Error('机器人回执不是有效 JSON。'));}
      });
    });
    const deadline=setTimeout(()=>request.destroy(new Error('SSH 内部 RPC 响应超时；执行结果可能未知，不自动重发。')),service.startsWith('Get')?20000:10000);
    request.on('close',()=>clearTimeout(deadline));request.on('error',reject);request.end(body);
  });
  }
  if(response.code!==1000){const error=new Error('机器人 RPC 返回错误：'+response.code);error.rpcCode=response.code;throw error;}
  const data=typeof response.data==='string'?JSON.parse(response.data):response.data;
  if(!data||typeof data!=='object'||Array.isArray(data))throw new Error('机器人状态格式异常。');
  const code=data.header?.code??data.header?.header?.code??data.response?.header?.code;
  if(code!==undefined&&code!==0){const error=new Error('机器人服务返回错误：'+code);error.serviceCode=code;throw error;}
  return sanitize(data);
}

export async function getRobotInfo(signal){
  const data=await callRobot('GetRobotState',{},signal);
  if(data.series!==robotModel||data.sn!==expectedSerial)throw new Error('机器人型号或序列号不匹配，请核对配置和设备。');
  return {host,rpc_port:port,name:data.name,series:data.series,serial:data.sn,firmware:data.software_version,
    capabilities:{firmware_policy:firmwarePolicy,firmware_version_restricted:false,
      availability:'determined_by_interface_responses',
      ...(isT1?{protocol_profile:'determined_by_active_configuration_and_services'}:{native_action_library:true,native_led_matrix:true,t1_transform:false}),
      physical_execution_confirmed:false}};
}

export async function getMotionState(signal){
  const robot=await getRobotInfo(signal);
  const data=await callRobot('GetMcAction',{},signal);
  if(!data.info||typeof data.info!=='object')throw new Error('未取得运动状态。');
  return {robot,reported_state:data.info};
}

export async function getNetworkState(signal){
  const robot=await getRobotInfo(signal);
  const data=await callRobot('GetNetworkState',{},signal);
  return {robot,network:data};
}

// Compatibility envelope for the verified control state machines. Raw callRobot
// stays available to the article reader; no unrestricted RPC tool is exposed.
export async function callRobotService(service,payload={},signal){
  return {host,rpc_port:port,service,data:await callRobot(service,payload,signal)};
}
