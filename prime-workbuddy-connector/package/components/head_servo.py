"""Finite native SetServo client for the verified T1 firmware; no retries."""
import json
import shlex
import sys

from suite_common import MODEL

if MODEL != 'T1':
    raise RuntimeError('此工具仅支持 T1')
from ssh_transport import connection_identity, connect

FIRMWARE = 'qy2501_2_v2d2-soc0-v1.0.0.1-R-202609272355'
MODES = {
    'biped': ('BIPED_STAND_DEFAULT', 'BIPED_LOCOMOTION_WBC'),
    'quadruped': ('QUADRUPED_STAND_DEFAULT', 'QUADRUPED_LOCOMOTION_DEFAULT'),
}

REMOTE = r'''
import json,sys,urllib.request,uuid
import rclpy
from aimdk_msgs.srv import SetServo
from rosidl_runtime_py.convert import message_to_ordereddict
spec=json.loads(sys.argv[1])
def read(service):
    body=json.dumps({'service_name':'/aimdk_5Fmsgs/srv/'+service,'service_type':service,'data':'{}'}).encode()
    req=urllib.request.Request('http://127.0.0.1:50091/rpc/interface.ProductionTesterSrv/Call',data=body,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=4) as res:
        raw=res.read(1048577)
    if len(raw)>1048576:raise RuntimeError('Robot query too large; no servo command sent')
    outer=json.loads(raw)
    if outer.get('code')!=1000:raise RuntimeError('Robot query rejected; no servo command sent')
    data=outer['data'];data=json.loads(data) if isinstance(data,str) else data
    if data.get('header',{}).get('code',0)!=0:raise RuntimeError('Robot query failed; no servo command sent')
    return data
node=None
submitted=False
try:
    rclpy.init()
    node=rclpy.create_node('workbuddy_servo_'+uuid.uuid4().hex[:12])
    client=node.create_client(SetServo,'/aimdk_5Fmsgs/srv/SetServo')
    if not client.wait_for_service(timeout_sec=4):raise RuntimeError('Native SetServo unavailable; no command sent')
    # The launcher has already verified this exact SSH transport.
    motion=read('GetMcAction')['info']
    if motion.get('status',{}).get('value')!=100 or motion.get('action_desc')!=spec['source_action']:
        raise RuntimeError('Robot body state changed; no servo command sent')
    request=SetServo.Request();request.position=spec['position'];request.speed=200
    submitted=True
    future=client.call_async(request)
    rclpy.spin_until_future_complete(node,future,timeout_sec=8)
    if not future.done():raise RuntimeError('Native SetServo result unknown; do not replay')
    response=message_to_ordereddict(future.result())
    print(json.dumps({'ok':True,'data':response,'transport':'ssh_ros2_native','requests_sent':1,'physical_position_confirmed':False}),flush=True)
except Exception as error:
    print(json.dumps({'ok':False,'error':str(error),'submitted':submitted,'automatic_retry':False}),flush=True)
finally:
    if node is not None:node.destroy_node()
    if rclpy.ok():rclpy.shutdown()
'''


def validate_request(value):
    if not isinstance(value, dict):
        raise ValueError('Invalid head camera request')
    target = value.get('target')
    if target not in MODES or type(value.get('prepare_transform', False)) is not bool:
        raise ValueError('Invalid head camera target')
    prepare = value.get('prepare_transform', False)
    if prepare and target != 'quadruped':
        raise ValueError('Only quadruped camera stow can precede a transform')
    allowed = ('BIPED_LOCOMOTION_WBC',) if prepare else MODES[target]
    if value.get('source_action') not in allowed:
        raise ValueError('Body mode does not permit head camera movement')
    return {'position': 90 if target == 'biped' else 0, 'source_action': value['source_action']}


def align(value, ssh=None):
    spec = validate_request(value)
    owns_session = ssh is None
    if owns_session:
        ssh = connect()
    robot = connection_identity(ssh)
    spec.update(serial=robot['sn'], firmware=robot.get('software_version'))
    # Source vendor ROS environments, then run a finite client. Script is a
    # quoted argument: setup scripts must not consume the Python input.
    # No password, token or key material is present in these arguments.
    command = ('source /opt/ros/humble/setup.bash >/dev/null && '
               'source /robot/software/interface/setup.bash >/dev/null && '
               'exec timeout 24s /usr/bin/python3 -u -c ' + shlex.quote(REMOTE)
               + ' ' + shlex.quote(json.dumps(spec)))
    stdin, stdout, stderr = ssh.exec_command('bash -c ' + shlex.quote(command), timeout=50)
    stdin.channel.shutdown_write()
    result = None
    size = 0
    for line in stdout:
        size += len(line)
        if size > 65536:
            raise RuntimeError('Native servo receipt too large; result unknown, do not replay')
        try:
            candidate = json.loads(line)
            if isinstance(candidate, dict) and 'ok' in candidate:
                result = candidate
        except ValueError:
            pass
    code = stdout.channel.recv_exit_status()
    if result is None:
        raise RuntimeError('Native servo did not return a receipt; result unknown, do not replay')
    if code != 0:
        return {'ok': False, 'error': 'Native servo client did not exit normally',
                'receipt': result, 'automatic_retry': False}
    return result


if __name__ == '__main__':
    try:
        result = align(json.loads(sys.stdin.readline(8193)))
    except Exception as error:
        result = {'ok': False, 'error': str(error), 'automatic_retry': False}
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result.get('ok') else 1)
