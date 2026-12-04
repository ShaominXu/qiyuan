"""PC image -> silent MP4 -> isolated robot media -> existing display UI."""
import argparse
import base64
import contextlib
import ctypes
from fractions import Fraction
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shlex
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from suite_common import ROOT, STATE as SUITE_STATE, HOST, SERIAL, RPC_PORT, FIRMWARE, MODEL, identity, atomic_json
import credentials
REMOTE_DIR='/robot/data/var/workbuddy-screen'
WIDTH,HEIGHT,FPS=480,272,10
MAX_IMAGE_BYTES=20*1024*1024
MAX_PIXELS=25_000_000
SERVICE=ROOT
STATE=SUITE_STATE/'screen'

class ScreenError(RuntimeError):
    def __init__(self,message,details):
        super().__init__(message);self.details=details

REMOTE=r'''
import hashlib,json,os,re,stat,subprocess,time,urllib.request
from pathlib import Path
request=json.loads(input())
ROOT=Path('/robot/data/var/workbuddy-screen')
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def http(path,payload=None,port=18080,timeout=8):
    body=None if payload is None else json.dumps(payload).encode()
    req=urllib.request.Request('http://127.0.0.1:'+str(port)+path,data=body,headers={'Content-Type':'application/json'})
    with opener.open(req,timeout=timeout) as response:
        raw=response.read(16385)
        if len(raw)>16384:raise RuntimeError('屏幕回执过大')
        return json.loads(raw)
def image_orientation():
    # Read the live body mode, including changes made outside this CLI. This is
    # separate from the camera servo and its locally cached video orientation.
    reply=http('/rpc/interface.ProductionTesterSrv/Call',
        {'service_name':'/aimdk_5Fmsgs/srv/GetMcAction','service_type':'GetMcAction','data':'{}'},
        port=request['rpc_port'],timeout=4)
    if reply.get('code')!=1000:raise RuntimeError('当前形态查询被拒绝，未发送播放请求')
    data=reply.get('data')
    if isinstance(data,str):data=json.loads(data)
    if not isinstance(data,dict) or data.get('header',{}).get('code') not in (0,'0'):
        raise RuntimeError('当前形态回执无效，未发送播放请求')
    info=data.get('info') or {}
    action=info.get('action_desc')
    if (info.get('status',{}).get('value')!=100 or not isinstance(action,str)
        or '_TO_' in action or 'RECOVERY' in action):
        raise RuntimeError('当前形态未稳定，无法自动确定图片方向，未发送播放请求')
    if action.startswith('BIPED_'):mode='biped'
    elif action.startswith('QUADRUPED_') or action=='QUAD_LIE_DOWN':mode='quadruped'
    else:raise RuntimeError('当前形态未知，无法自动确定图片方向，未发送播放请求')
    # Screen playback through the existing display_ui is upright in BOTH forms,
    # verified on the configured T1. The SDK's biped 180-degree correction is
    # for head_stereo_left CAMERA frames, not for PlayEmotion screen media.
    # Preserve the source direction and let the native display own orientation.
    return {'mode':mode,'rotation_degrees':0,'orientation_managed_by':'native_display_ui',
            'action_desc':action,'source':'GetMcAction'}
def protected():
    result={name:[] for name in ('mc_main','hal_audio')}
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            name=(p/'comm').read_text().strip()
            if name in result:
                fields=(p/'stat').read_text().rsplit(')',1)[1].split()
                result[name].append([int(p.name),fields[19]])
        except OSError:pass
    return {name:sorted(items) for name,items in result.items()}
def display_runtime():
    # This firmware starts Flutter via systemd, outside EmAppService's registry.
    # Confirm the existing renderer instead of starting a competing DRM owner.
    renderers=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            if (p/'comm').read_text().strip()!='flutter-pi':continue
            argv=(p/'cmdline').read_bytes().decode().rstrip('\0').split('\0')
            fields=(p/'stat').read_text().rsplit(')',1)[1].split()
            renderers.append({'pid':int(p.name),'start_ticks':fields[19],'argv':argv,
                              'cgroup':(p/'cgroup').read_text().strip()})
        except FileNotFoundError:continue
    result['display_renderers']=renderers
    if len(renderers)!=1:
        raise RuntimeError('屏幕渲染进程数量异常（'+str(len(renderers))+'），可能争用显示设备；未发送播放请求')
    renderer=renderers[0]
    if not renderer['argv'] or Path(renderer['argv'][-1]).name!='display_ui':
        raise RuntimeError('现有屏幕渲染进程身份不匹配，未发送播放请求')
    cgroups=[line.split(':',2)[-1] for line in renderer['cgroup'].splitlines()]
    units={path.split('/')[-1] for path in cgroups}
    known=units.intersection({'display_ui.service','display_ui.scope'})
    if len(known)!=1:raise RuntimeError('原厂渲染进程不属于已核对的屏幕 service/scope，未发送播放请求')
    unit=known.pop()
    service=subprocess.run(['systemctl','show',unit,
        '--property=ActiveState,SubState,MainPID,ControlGroup'],capture_output=True,text=True,timeout=5)
    properties=dict(line.split('=',1) for line in service.stdout.splitlines() if '=' in line)
    result['display_service']=properties
    owned=(properties.get('MainPID')==str(renderer['pid']) if unit.endswith('.service')
           else properties.get('ControlGroup') in cgroups)
    if (service.returncode!=0
        or properties.get('ActiveState')!='active' or properties.get('SubState')!='running'
        or not owned):
        raise RuntimeError('原生屏幕服务未运行或渲染进程归属不匹配，未发送播放请求')
    result['display_runtime_source']='systemd'
    result['display_runtime_unit']=unit
    # The app registry does not own this systemd service. Its reply is optional
    # diagnostic data and never a prerequisite for using the native renderer.
    try:
        app=http('/rpc/aimdk.protocol.EmAppService/GetAppInfo',{'app':'display_ui'},50081,timeout=1)
        result['display_application']=app.get('info',{})
        result['display_application_query']=app
        info=app.get('info',{})
        if (app.get('header',{}).get('code') not in (0,'0') or info.get('app')!='display_ui'
            or info.get('state')!='State_RUNNING' or info.get('pid')!=renderer['pid']):
            result['display_warning']='应用管理器与实际服务状态不一致；已核对 systemd 与唯一原厂渲染进程。'
    except Exception as error:
        result['display_application_query_error']=str(error)
result={'request_sent':False,'robot_motion_requests_sent':0,'system_files_modified':False,'screen_port':18080}
try:
    boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    result.update(boot_id=boot,protected_before=protected())
    root=http('/')
    if root.get('message')!='Display UI HTTP Server':raise RuntimeError('原生屏幕服务身份不匹配')
    result['display_status']=http('/api/status')
    if result['display_status'].get('status')!='running':raise RuntimeError('原生屏幕 HTTP 服务未就绪')
    display_runtime()
    result['resolution']=Path('/sys/class/graphics/fb0/virtual_size').read_text().strip()
    if result['resolution'] not in ('480,272','960,272'):raise RuntimeError('显示分辨率发生变化，未发送播放请求')
    action=request['action']
    if action not in ('check','show','restore'):raise RuntimeError('未知屏幕操作')
    if action=='show' or request.get('read_orientation'):
        result['image_orientation']=image_orientation()
    if action!='check':
        if request['expected_boot']!=boot:raise RuntimeError('机器人已重启，请重新调用工具')
        if action=='show':
            if request.get('expected_resolution')!=result['resolution']:raise RuntimeError('上传期间屏幕分辨率改变，未播放')
            if request.get('expected_mode')!=result['image_orientation']['mode']:
                raise RuntimeError('图片准备期间机器人形态改变，图片方向已过期，未发送播放请求')
            if request.get('expected_rotation_degrees')!=result['image_orientation']['rotation_degrees']:
                raise RuntimeError('图片准备期间方向策略改变，图片方向已过期，未发送播放请求')
            path=Path(request['remote_path'])
            if path.parent!=ROOT or not re.fullmatch(r'image-[0-9a-f]{64}\.mp4',path.name):raise RuntimeError('展示文件路径无效')
            if ROOT.is_symlink() or not path.is_file() or path.is_symlink() or path.resolve().parent!=ROOT:raise RuntimeError('展示文件不是独立目录中的普通文件')
            if path.stat().st_size>6*1024*1024:raise RuntimeError('展示文件过大')
            if hashlib.sha256(path.read_bytes()).hexdigest()!=request['media_sha256']:raise RuntimeError('上传文件校验失败')
            endpoint='/PlayEmotion'
            payload={'type':'file','emotion_ids':[],'file_paths':[str(path)],'priority':0,'loop_count':1}
        else:
            # The native default request has a lower priority than active user media.
            # The documented calm preset can replace our priority-0 image at the same
            # priority, then yield to the native default when its one playback ends.
            endpoint='/PlayEmotion'
            payload={'type':'emotion','emotion_ids':[10],'file_paths':[],'priority':0,'loop_count':1}
            result.update(restore_preset_id=10,restoration_stage='native_calm_then_default')
        if Path('/proc/sys/kernel/random/boot_id').read_text().strip()!=boot:raise RuntimeError('机器人已重启，未发送屏幕请求')
        result['request_sent']=True
        print(json.dumps({'event':'display_request_committed','action':action}),flush=True)
        receipt=http(endpoint,payload)
        result['receipt']=receipt
        if receipt.get('success') is not True or receipt.get('code')!=0:raise RuntimeError('屏幕服务拒绝请求，不自动重发')
        result['accepted']=True
    result['protected_after']=protected()
    result['protected_processes_unchanged']=result['protected_before']==result['protected_after']
    result['ok']=True
except Exception as error:
    result.update(ok=False,error=str(error))
print(json.dumps(result,ensure_ascii=False),flush=True)
'''

def initialize(service):
    if Path(service).resolve() != ROOT.resolve():
        raise RuntimeError('屏幕入口与服务目录不一致。')


@contextlib.contextmanager
def operation_lock():
    with credentials.file_lock('screen'):
        yield


def duration(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not 1<=value<=120 or value!=value:raise ValueError('显示时长应为 1～120 秒')
    return float(value)

def prepare_image(file_path,seconds,width=480):
    if width not in (480,960):raise ValueError("未支持的屏幕宽度")
    WIDTH=width
    from PIL import Image,ImageOps
    import av
    seconds=duration(seconds)
    path=Path(file_path)
    if not path.is_absolute() or str(path).startswith(('\\\\', '//')):raise ValueError('请提供电脑本地磁盘上的绝对文件路径')
    if not path.is_file() or path.suffix.lower() not in ('.jpg','.jpeg','.png','.webp','.bmp'):raise ValueError('请选择 JPG、PNG、WebP 或 BMP 图片文件')
    if not 0<path.stat().st_size<=MAX_IMAGE_BYTES:raise ValueError('图片不得超过 20 MB')
    raw=path.read_bytes()
    if len(raw)>MAX_IMAGE_BYTES:raise ValueError('图片不得超过 20 MB')
    digest=hashlib.sha256(raw).hexdigest()
    STATE.mkdir(parents=True,exist_ok=True)
    target=STATE/('prepared-'+hashlib.sha256((digest+':'+str(seconds)+':h264-'+str(WIDTH)+'x272-native-v4').encode()).hexdigest()+'.mp4')
    from io import BytesIO
    with Image.open(BytesIO(raw)) as original:
        if original.width*original.height>MAX_PIXELS:raise ValueError('图片不得超过 2500 万像素')
        image=ImageOps.exif_transpose(original).convert('RGBA')
        fitted=ImageOps.contain(image,(WIDTH,HEIGHT),Image.Resampling.LANCZOS)
        canvas=Image.new('RGB',(WIDTH,HEIGHT),(0,0,0))
        canvas.paste(fitted,((WIDTH-fitted.width)//2,(HEIGHT-fitted.height)//2),fitted)
    frames=round(seconds*FPS)
    temporary=target.with_name(target.stem+'.'+secrets.token_hex(8)+'.tmp.mp4')
    try:
        with av.open(str(temporary),'w',format='mp4',options={'movflags':'+faststart'}) as container:
            stream=container.add_stream('libx264',rate=FPS)
            stream.width=WIDTH;stream.height=HEIGHT;stream.pix_fmt='yuv420p'
            stream.options={'crf':'20','preset':'veryfast','profile':'baseline','tune':'stillimage'}
            deadline=time.monotonic()+45
            for index in range(frames):
                if time.monotonic()>deadline:raise RuntimeError('图片转换超时，未上传或播放')
                frame=av.VideoFrame.from_image(canvas);frame.pts=index;frame.time_base=Fraction(1,FPS)
                for packet in stream.encode(frame):container.mux(packet)
            for packet in stream.encode():container.mux(packet)
        if temporary.stat().st_size>6*1024*1024:raise ValueError('生成的视频超过屏幕工具限制')
        with av.open(str(temporary)) as check:
            if len(check.streams.audio)!=0 or len(check.streams.video)!=1:raise RuntimeError('转换结果不是单路无声视频')
            stream=check.streams.video[0]
            if (stream.width,stream.height)!=(WIDTH,HEIGHT) or stream.codec_context.name!='h264':raise RuntimeError('视频格式校验失败')
            next(check.decode(video=0))
        os.replace(temporary,target)
    finally:temporary.unlink(missing_ok=True)
    return {'file':str(path),'local_media':str(target),'source_sha256':digest,'media_sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'duration_seconds':frames/FPS,'width':WIDTH,'height':HEIGHT,'fps':FPS,'has_audio':False,'fit':'contain','rotation_degrees':0,'rotation':'EXIF; screen orientation managed by native display_ui'}

@contextlib.contextmanager
def connection():
    with credentials.connection() as ssh:
        yield ssh


def remote(ssh,request):
    stdin,stdout,stderr=ssh.exec_command('python3 -u -c '+shlex.quote(REMOTE),timeout=25)
    stdin.write(json.dumps(request)+'\n');stdin.channel.shutdown_write()
    raw=stdout.read(32769).decode('utf-8');error=stderr.read(2000).decode('utf-8',errors='replace')
    if stdout.channel.recv_exit_status() or len(raw)>32768:raise RuntimeError('屏幕请求结果未知，不自动重发：'+error[-500:])
    result=json.loads(raw.strip().splitlines()[-1])
    if not result.get('ok'):
        raise ScreenError(result.get('error','屏幕操作未确认')+('；请求可能已发送，不自动重发' if result.get('request_sent') else ''),result)
    return result

def upload(ssh,media):
    remote_path=REMOTE_DIR+'/image-'+media['media_sha256']+'.mp4'
    temporary=REMOTE_DIR+'/.upload-'+secrets.token_hex(16)
    with ssh.open_sftp() as sftp:
        sftp.get_channel().settimeout(15)
        try:info=sftp.lstat(REMOTE_DIR)
        except FileNotFoundError:sftp.mkdir(REMOTE_DIR,mode=0o755);info=sftp.lstat(REMOTE_DIR)
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):raise RuntimeError('独立媒体目录已被替换，不写入')
        try:
            info=sftp.lstat(remote_path)
            if not stat.S_ISREG(info.st_mode):raise RuntimeError('目标展示文件不是普通文件')
            with sftp.open(remote_path,'rb') as existing:
                raw=existing.read(6*1024*1024+1)
            if hashlib.sha256(raw).hexdigest()!=media['media_sha256']:raise RuntimeError('已有同名展示文件校验失败，不覆盖')
            return remote_path,False
        except FileNotFoundError:pass
        try:
            with sftp.open(temporary,'wxb') as output:
                with Path(media['local_media']).open('rb') as source:
                    while True:
                        block=source.read(65536)
                        if not block:break
                        output.write(block)
            sftp.chmod(temporary,0o644)
            sftp.rename(temporary,remote_path)
        except Exception:
            try:sftp.remove(temporary)
            except OSError:pass
            raise
    return remote_path,True

def execute(action,request):
    with operation_lock():
        if action=='prepare':return {'ok':True,'prepared':prepare_image(request['file_path'],request.get('duration_seconds',15)),'robot_files_modified':False,'display_requests_sent':0}
        media=None
        authentication=credentials.status()
        if action=='check' and not authentication.get('configured'):
            return {'ok':True,'host':HOST,'serial':SERIAL,'ready':False,'needs_auth':True,'credentials':authentication,'display_requests_sent':0,'robot_files_modified':False}
        with connection() as ssh:
            before=remote(ssh,{'action':'check',**({'read_orientation':True,'rpc_port':RPC_PORT} if action=='show' else {})})
            if action=='check':return {'ok':True,'host':HOST,'serial':SERIAL,'ready':True,'needs_auth':False,'screen':before,'robot_files_modified':False,'display_requests_sent':0,'physical_display_visually_verified':False}
            if action=='show':
                orientation=before['image_orientation']
                media=prepare_image(request['file_path'],request.get('duration_seconds',15),int(before['resolution'].split(',')[0]))
                media['image_orientation']=orientation
                path,created=upload(ssh,media)
                result=remote(ssh,{'action':'show','expected_boot':before['boot_id'],'expected_resolution':before['resolution'],'expected_mode':orientation['mode'],'expected_rotation_degrees':orientation['rotation_degrees'],'rpc_port':RPC_PORT,'remote_path':path,'media_sha256':media['media_sha256']})
                result.update(host=HOST,serial=SERIAL,prepared=media,remote_path=path,media_uploaded=created,robot_files_modified=created,display_requests_sent=1,physical_display_visually_verified=False,
                    note='原生屏幕服务已受理；实际屏幕画面需现场确认。无声视频播放一次，到时由原生界面恢复，其他原生表情可能提前接管。')
            elif action=='restore':
                result=remote(ssh,{'action':'restore','expected_boot':before['boot_id']})
                result.update(host=HOST,serial=SERIAL,robot_files_modified=False,display_requests_sent=1,physical_display_visually_verified=False)
                result['note']='切回原生平静表情10，播放一次后回到原生默认；不提高优先级，高优先级的原生表情可能拒绝或提前接管。'
            else:raise ValueError('未知操作')
            STATE.mkdir(parents=True,exist_ok=True)
            atomic_json(STATE/'last-result.json',result)
            return result

def main():
    if MODEL != 'T1':
        raise RuntimeError('此工具仅支持 T1')
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=('check','prepare','show','restore'))
    parser.add_argument('--service-dir',default=str(ROOT))
    parser.add_argument('--request',help='UTF-8 JSON request file; show/prepare only')
    args=parser.parse_args();initialize(args.service_dir)
    if args.request:
        if args.action not in ('show','prepare'):raise ValueError('--request 仅用于 show 或 prepare')
        request_path=Path(args.request)
        if not request_path.is_absolute() or str(request_path).startswith(('\\\\', '//')):raise ValueError('请求文件须为本地绝对路径')
        if not request_path.is_file():raise FileNotFoundError('请求文件不存在：'+str(request_path))
        if request_path.stat().st_size>65536:raise ValueError('请求文件过大')
        request=json.loads(request_path.read_text(encoding='utf-8-sig'))
    else:request=json.loads(sys.stdin.readline()) if args.action in ('show','prepare') else {}
    if not isinstance(request,dict):raise ValueError('请求须为 JSON 对象')
    print(json.dumps(execute(args.action,request),ensure_ascii=False))

if __name__=='__main__':
    try:main()
    except Exception as error:
        if STATE is not None and isinstance(error,ScreenError):
            STATE.mkdir(parents=True,exist_ok=True);atomic_json(STATE/'last-result.json',error.details)
        print(json.dumps({'ok':False,'error':str(error),'automatic_retry':False,
            **({'screen':error.details} if isinstance(error,ScreenError) else {})},ensure_ascii=False));sys.exit(1)
