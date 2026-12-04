"""Q1 native App entry points; never sends direct joint or mode commands."""
import argparse,json,sys,time,uuid
from pathlib import Path
from suite_common import MODEL,STATE,identity,atomic_json,file_lock,motion_submission_lock
from ssh_transport import connect,rpc_client
from q1_native_completion import CompletionWatch

FIRMWARE='qy2502_1_v2d0-soc0-v1.0.1.0-R-202610141130'
# Installed Q1 MotionInfo explicitly maps motion_id + action_type to InteractWithId.
# No T1 transform / servo codes and no unbounded velocity publishing.
ACTIONS={
 'wave_hand':3001,'handshake':3002,'waving':3004,'happy_emotion':3005,
 'heart_gesture':3007,'cheer_up':3008,'stretch':3010,'hug':3018,'reject':3021,
 'lie_down':3044,'stand_up':3045,'dance_a':3046,'dance_b':3047,'dance_c':3048,
 'fist_bump_left':3055,'fold_pose':3057,'lie_face_down':3060,
}
POSTURES={'lie_down','stand_up','fold_pose','lie_face_down'}
STANDING={'BIPED_WALK_RUN','BIPED_QUIET_WALK','BIPED_BLIND_TERRAIN','BIPED_WHOLE_BODY_CTRL'}
EMOTIONS={'calm':3001,'cool':3002,'happy':3003,'curious':3004,'confused':3005,
          'naughty':3006,'admire':3007,'coquettish':3008,'sleepy':3009,'wink':3010,
          'close_eyes':3011,'look_around':3012}
PENDING=STATE/'q1-native-pending.json'
LAST=STATE/'q1-native-last.json'
ALLOWED={'GetRobotState','GetMcAction','GetMotionList','GetMcPresetMotionState','GetVolume','GetMute',
         'InteractWithId','PlayMove','PlayDefaultEmoji','SetVolume'}

def rpc(service,payload=None):
 if service not in ALLOWED:raise ValueError('不支持的 Q1 原生服务')
 client=rpc_client(connect())
 try:
  body={'service_name':'/aimdk_5Fmsgs/srv/'+service,'service_type':service,'data':json.dumps(payload or {})}
  client.request('POST','/rpc/interface.ProductionTesterSrv/Call',json.dumps(body),{'Content-Type':'application/json','Timeout':'5s'})
  response=client.getresponse();raw=response.read(1048577)
  if response.status!=200 or len(raw)>1048576:raise RuntimeError('原生回执异常；不自动重发')
  outer=json.loads(raw)
  if outer.get('code')!=1000:raise RuntimeError('原生接口拒绝：'+str(outer.get('code')))
  data=outer.get('data');data=json.loads(data) if isinstance(data,str) else data
  if not isinstance(data,dict):raise RuntimeError('原生回执格式异常')
  header=data.get('header',data.get('response',{}));code=header.get('code',header.get('header',{}).get('code'))
  if code!=0:raise RuntimeError('原生业务拒绝：'+str(code)+'；不自动重发')
  status=header.get('status')
  if status is not None and (status.get('value')!=1 or status.get('reason',0)!=0):raise RuntimeError('原厂业务状态未成功：'+str(status))
  if 'success' in data and data['success'] is not True:raise RuntimeError('原厂仲裁未接受请求；不绕过保护、不重发')
  return data
 finally:client.close()

def pending():
 # Legacy records are only used by the optional compatibility cleanup tool.
 try:return json.loads(PENDING.read_text(encoding='utf-8'))
 except FileNotFoundError:return None

def last_task():
 try:return json.loads(LAST.read_text(encoding='utf-8'))
 except FileNotFoundError:return None

def inventory():
 data=rpc('GetMotionList');rows=data.get('motion_list')
 if not isinstance(rows,list):raise RuntimeError('原厂动作库格式异常')
 return rows

def motion_state():return rpc('GetMcAction')['info']

def execute(kind,args):
 robot=identity(check_firmware=kind not in ('status','list','screen_check'))
 if kind=='list':
  return {'ok':True,'robot':robot,'native_library':inventory(),'connector_actions':list(ACTIONS),'emotions':EMOTIONS,
          'turn_commands':['left','right','half_turn','full_turn'],'completion_requires_onsite_confirmation':False}
 if kind=='status':return {'ok':True,'robot':robot,'reported_state':motion_state(),'last_task':last_task(),
                           'pending':None,'requires_onsite_confirmation':False,'physical_completion_confirmed':False}
 if kind=='screen_check':
  ssh=connect();_,out,err=ssh.exec_command('for p in /dev/serial/by-id/usb-CherryUSB_QiYuan_Q1_LED-MATRX_*; do if test -e "$p"; then printf Q1_LED_READY; break; fi; done',timeout=8)
  ready=out.read(100)==b'Q1_LED_READY'
  return {'ok':ready,'robot':robot,'screen_type':'native_led_matrix','device_present':ready,'emotions':EMOTIONS,'custom_image_supported':False,'writes_sent':0}
 if kind=='volume':
  value=args.get('volume')
  if type(value)!=int or not 0<=value<=100:raise ValueError('音量范围 0～100')
  return {'ok':True,'receipt':rpc('SetVolume',{'audio_volume':value}),'volume':rpc('GetVolume')['audio_volume']}
 if kind=='emotion':
  name=args.get('emotion')
  if name not in EMOTIONS:raise ValueError('不支持的 Q1 表情')
  receipt=rpc('InteractWithId',{'interaction_id':EMOTIONS[name],'type':1,'token':{'source':'workbuddy-q1'}})
  return {'ok':True,'accepted':True,'receipt':receipt,'physical_completion_confirmed':False}
 # Serialize submissions; the latest receipt is diagnostic, never a prerequisite
 # for a new user request. Old pending files do not block any motion submission.
 with file_lock('q1-motion'),motion_submission_lock():
  if kind=='confirm':
   previous=pending()
   if args.get('observed_stable') is not True:raise ValueError('需现场明确确认该动作已结束且姿态稳定')
   if not previous or args.get('task_id')!=previous['task_id']:raise ValueError('任务编号不匹配')
   state=motion_state()
   if state.get('status',{}).get('value')!=100:raise RuntimeError('控制器未回报稳定运行模式，不能清除动作等待')
   previous.update(onsite_confirmed=True,confirmed_at=time.time(),reported_state=state)
   PENDING.unlink()
   return {'ok':True,'task':previous,'physical_completion_confirmed':True,'legacy_record_cleared':True}
  if kind=='stop':
   previous=last_task()
   if not previous or previous.get('onsite_confirmed') is True:
    return {'ok':True,'requests_sent':0,'note':'没有本连接器未结束的请求记录；不会抢占其他控制端'}
   if previous['kind']=='action' and previous['action'] in POSTURES:
    return {'ok':False,'requests_sent':0,'note':'原厂姿态动作不可软件打断，请现场使用原厂保护或急停；不会发送被动模式或断电命令'}
   service,payload=('PlayMove',{'direction':255,'step':0,'distance':0,'angle':0,'token':{'source':'workbuddy-q1'}}) if previous['kind'] in ('turn','move') else ('InteractWithId',{'interaction_id':0,'type':4,'token':{'source':'workbuddy-q1'}})
   receipt=rpc(service,payload)
   return {'ok':True,'accepted':True,'receipt':receipt,'task_id':previous['task_id'],'requires_onsite_confirmation':False,
           'stop_scope':'robot_native_current_motion','note':'原厂停止接口没有跨控制端任务ID，不能保证不影响后来接管的外部动作。'}
  if kind not in ('action','turn','move'):raise ValueError('未知操作')
  state=motion_state();mode=state.get('action_desc');status=state.get('status',{}).get('value')
  if status!=100:raise RuntimeError('控制器未回报稳定运行模式，未发送动作')
  if kind=='action':
   name=args.get('action')
   if name not in ACTIONS:raise ValueError('未开放此动作')
   matches=[x for x in inventory() if x.get('motion_id')==ACTIONS[name] and x.get('action_type')==4]
   if len(matches)!=1:raise RuntimeError('当前原厂动作库未提供唯一匹配的动作 ID 和类型，未发送动作')
   if name=='stand_up':
    if mode not in {'PASSIVE_DEFAULT','STORE_DEFAULT','LYING_DEFAULT'}:raise RuntimeError('当前状态不在已核对的原厂起身入口；不会强制切换')
   elif mode not in STANDING:raise RuntimeError('当前状态 '+str(mode)+' 不在稳定站立入口；不会自动解除保护或转换姿态')
   service='InteractWithId';payload={'interaction_id':ACTIONS[name],'type':4,'token':{'source':'workbuddy-q1'}}
  else:
   if mode not in {'BIPED_WALK_RUN','BIPED_QUIET_WALK'} or status!=100:raise RuntimeError('转向和短移仅允许标准/室内稳定站立，未发送动作')
   service='PlayMove';payload={'step':0,'distance':0,'angle':0,'token':{'source':'workbuddy-q1'}}
   if kind=='turn':
    # Q1 firmware truncates step to an integer (confirmed task log). A fractional
    # step falsely succeeds with duration_ms=0. Never send fractional steps.
    # The production tester JSON bridge also drops integer JSON values for float
    # fields. Encode integral float values as 1.0/2.0, not JSON integers.
    # TURN_AROUND always targets 180 degrees, regardless of step. Left/right
    # turns target 30 degrees per integral step; 12 steps request one full turn.
    options={'left':(4,1.0),'right':(5,1.0),'half_turn':(6,1.0),'full_turn':(4,12.0)}
    name=args.get('turn')
    if name not in options:raise ValueError('未知转向')
    payload['direction'],payload['step']=options[name]
   else:
    name=args.get('direction');distance=args.get('distance_m')
    if name not in ['forward','backward','left','right'] or type(distance) not in (int,float) or not .05<=distance<=.2:raise ValueError('仅支持 0.05～0.2 米原生短移')
    payload['direction']=['forward','backward','left','right'].index(name);payload['distance']=distance
  job={'task_id':str(uuid.uuid4()),'kind':kind,'action':name,'submitted_at':time.time(),'status':'committing','before':state}
  atomic_json(LAST,job)
  watch=None
  if kind=='action' and args.get('wait_for_completion') is True:
   watch=CompletionWatch(connect())
   payload['token']['source']='workbuddy-q1-'+job['task_id']
  try:
   receipt=rpc(service,payload);job.update(status='accepted',receipt=receipt)
  except Exception as e:
   if watch:watch.close()
   job.update(status='receipt_unknown',error=str(e));atomic_json(LAST,job);raise
  atomic_json(LAST,job)
  if watch:
   try:
    job['completion']=watch.wait(payload['token']['source'],ACTIONS[name],rpc)
   except Exception as e:
    job['completion']={'completed':False,'error':str(e)}
   finally:watch.close()
   atomic_json(LAST,job)
   if not job['completion']['completed']:
    return {'ok':False,'accepted':True,'task':job,'completion':job['completion'],'automatic_retry':False}
  return {'ok':True,'accepted':True,'task':job,'physical_completion_confirmed':False,'requires_onsite_confirmation':False,
          **({'completion':job['completion']} if watch else {}),
          'note':'原厂入口已受理；后续请求无需处理本地确认记录。受理不代表实体动作完成，不自动重发。'}

def main():
 if MODEL!='Q1':raise RuntimeError('此工具仅支持 Q1')
 parser=argparse.ArgumentParser();parser.add_argument('operation');args=parser.parse_args()
 try:
  raw=sys.stdin.read(65537)
  if len(raw)>65536:raise ValueError('请求过大')
  values=json.loads(raw) if raw.strip() else {}
  if not isinstance(values,dict):raise ValueError('请求必须为对象')
  print(json.dumps(execute(args.operation,values),ensure_ascii=False))
 except Exception as e:
  print(json.dumps({'ok':False,'error':str(e),'automatic_retry':False},ensure_ascii=False));sys.exit(1)
if __name__=='__main__':main()
