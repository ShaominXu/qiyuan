"""Finite T1 native linked transform. Runs from stdin code, never installed on robot."""
import json
import re
import time
import os
from datetime import datetime
from pathlib import Path

ANIMATION_ID = 9
RECEIPT_TIMEOUT_SECONDS = 15
TASK_TIMEOUT_SECONDS = 52
CONFIG = '/robot/software/task_engine/bin/cfg/motions/t1/posture.yaml'
TASK_LOG = '/robot/persist/log/task_engine/task_engine.log'
SERVO_LOG = '/robot/persist/log/hal_sensor/hal_sensor.log'
PROFILES = {
    'biped': ('QUADRUPED_LOCOMOTION_DEFAULT', 'QUADRUPED_TO_BIPED', 'BIPED_LOCOMOTION_WBC', 'biped', 90, 2),
    'quadruped': ('BIPED_LOCOMOTION_WBC', 'BIPED_TO_QUADRUPED', 'QUADRUPED_LOCOMOTION_DEFAULT', 'quad', 0, 1),
}


def inspect_config(config):
    """Recognize the ordinary native task by structure, not firmware version/id alone."""
    motions = config.get('motions', []) if isinstance(config, dict) else []
    candidates = [x for x in motions if isinstance(x, dict) and x.get('animation_id') == ANIMATION_ID]
    if len(candidates) != 1:
        return False
    item = candidates[0]
    if item.get('interrupt') is not False or item.get('extreme_motion', False) or item.get('obstacle_check') is not True:
        return False
    skills = item.get('skill_list', [])
    if len(skills) != 2:
        return False
    for source, command, landing, motor, angle, motor_type in PROFILES.values():
        found = [s for s in skills if isinstance(s, dict) and s.get('action_name') == source]
        if len(found) != 1:
            return False
        s = found[0]
        known_fields = {'action_name','motion_part','motion_action_name','audio','motor',
                        'support_app','lowest_battery','brightness_enable','action_black_list'}
        if set(s) - known_fields:
            return False
        if s.get('motion_action_name') != command or s.get('motor') != motor or s.get('motion_part') != 'posture':
            return False
        if any(k in s for k in ['pre_motor', 'post_motor', 'goal_action', 'current_action_list']):
            return False
    return True


class LogCursor:
    def __init__(self, path):
        self.path = Path(path)
        st = self.path.stat()
        self.inode, self.offset = st.st_ino, st.st_size

    def read(self):
        st = self.path.stat()
        if st.st_ino != self.inode or st.st_size < self.offset or st.st_size - self.offset > 2000000:
            raise RuntimeError('Native log rotated/truncated/overflowed; completion unknown, do not replay')
        with self.path.open('rb') as stream:
            stream.seek(self.offset)
            return stream.read(2000000).decode(errors='replace')


def evidence(task_text, servo_text, target, source_tag):
    source, command, landing, motor, angle, motor_type = PROFILES[target]
    # Correlate the request's unique source to the dispatch on the same server thread.
    lines = task_text.splitlines()
    requests = [x for x in lines if 'Received PlayAnimation request' in x]
    own = [x for x in requests if source_tag in x and re.search(r'animation_id[：:]\s*9\b', x)]
    if len(requests) > 1:
        raise RuntimeError('Another native animation request intervened; no further commands sent')
    trace = None
    if len(own) == 1:
        # Native dispatch may run on another executor: require exactly one animation dispatch
        # after our unique request, rather than inferring ownership from body mode alone.
        remaining = task_text[task_text.index(own[0]):]
        traces = re.findall(r'\[trace:([^\]]+)\] dispatch task=AnimationTask', remaining)
        if len(set(traces)) > 1:
            raise RuntimeError('Ambiguous native animation ownership; do not replay')
        if traces:
            trace = traces[0]
    scoped = [x for x in lines if trace and '[trace:' + trace + ']' in x]
    action_ok = any("action: '" + command + "'" in x and 'ActionSkill成功' in x for x in scoped)
    motor_ok = any('MotorSkill成功' in x and 'motor_type: ' + str(motor_type) in x for x in scoped)
    task_done = any('task=AnimationTask completed' in x for x in scoped)
    targets = list(re.finditer(r'Servo RPC target: angle=(\d+) degrees, ref_position=(\d+), cmd_position=(\d+), speed=(\d+)', servo_text))
    if len(targets) > 1 or (targets and int(targets[0][1]) != angle):
        raise RuntimeError('Another servo command intervened; do not replay')
    arrived = False
    speed = None
    timing = {}
    def timestamp(line):
        match = re.search(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\]', line)
        return datetime.fromisoformat(match[1]) if match else None
    if targets:
        match = targets[0]
        speed = int(match[4])
        following = servo_text[match.end():]
        arrived = bool(re.search(r'Servo first arrival: diff=-?\d+', following)) and 'Servo torque limit set to 25%' in following
        action_line = next((x for x in scoped if "action: '" + command + "'" in x and 'ActionSkill成功' in x), '')
        servo_line = next((x for x in servo_text.splitlines() if 'Servo RPC target:' in x), '')
        arrival_line = next((x for x in following.splitlines() if 'Servo first arrival:' in x), '')
        action_at, servo_at, arrival_at = map(timestamp, [action_line, servo_line, arrival_line])
        if action_at and servo_at:
            timing['servo_after_action_acceptance_ms'] = round((servo_at-action_at).total_seconds()*1000)
        if servo_at and arrival_at:
            timing['servo_arrival_after_command_ms'] = round((arrival_at-servo_at).total_seconds()*1000)
    return {'trace_id': trace, 'action_started': action_ok, 'motor_accepted': motor_ok,
            'task_completed': task_done, 'servo_arrival_reported': arrived,
            'speed_steps_per_second': speed,
            'timing': timing,
            'completed': action_ok and motor_ok and task_done and arrived}


def read_rpc(service):
    import urllib.request
    body = json.dumps({'service_name': '/aimdk_5Fmsgs/srv/' + service, 'service_type': service, 'data': '{}'}).encode()
    req = urllib.request.Request('http://127.0.0.1:50091/rpc/interface.ProductionTesterSrv/Call', data=body,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=4) as response:
        raw = response.read(1048577)
    if len(raw) > 1048576:
        raise RuntimeError('Robot reply too large')
    result = json.loads(raw)
    if result.get('code') != 1000:
        raise RuntimeError('Robot query rejected')
    data = result['data']
    return json.loads(data) if isinstance(data, str) else data


def validate_receipt(data):
    header = data.get('header', {})
    return (data.get('success') is True and header.get('header', {}).get('code') == 0
            and header.get('status', {}).get('reason') == 0
            and header.get('status', {}).get('value') in (1, 400))


def main(spec, runtime=None):
    phase_start = time.monotonic()
    node = None
    ros = None
    result = {'ok': False, 'available': False, 'submitted': False, 'completed': False,
              'automatic_retry': False, 'profile': 'native_linked_transform', 'animation_id': ANIMATION_ID,
              'phase_timing_ms': {}}
    try:
        robot = spec.get('robot_identity') or read_rpc('GetRobotState')
        if robot.get('series') != 'T1' or robot.get('sn') != spec['serial']:
            raise RuntimeError('Robot identity mismatch; no command sent')
        # Match the installed task engine's DDS transport in this finite client
        # only. Do not edit the vendor profile or any system configuration.
        dds_profile = Path('/robot/software/entry/cfg/develop/ros_dds_configuration.xml')
        if dds_profile.is_file():
            os.environ.setdefault('FASTRTPS_DEFAULT_PROFILES_FILE', str(dds_profile))
        try:
            import yaml
            import rclpy
            from aimdk_msgs.srv import PlayAnimation
            from rosidl_runtime_py.convert import message_to_ordereddict
            ros = rclpy
        except ImportError:
            return dict(result, ok=True, reason='native_linked_runtime_unavailable')
        p = Path(CONFIG)
        supported = p.is_file() and inspect_config(yaml.safe_load(p.read_text()))
        if not supported:
            return dict(result, ok=True, reason='native_linked_configuration_unavailable')
        task_log, servo_log = LogCursor(TASK_LOG), LogCursor(SERVO_LOG)
        if runtime is None:
            rclpy.init()
            node = rclpy.create_node('workbuddy_transform_' + spec['request_id'])
            client = node.create_client(PlayAnimation, '/aimdk_5Fmsgs/srv/PlayAnimation')
        else:
            node = runtime.node
            client = runtime.client(PlayAnimation, '/aimdk_5Fmsgs/srv/PlayAnimation')
        if not client.wait_for_service(timeout_sec=12):
            raise RuntimeError('Native linked task is configured but its service is unavailable; no sequential fallback or motion sent')
        result['available'] = True
        result['phase_timing_ms']['prepare'] = round((time.monotonic()-phase_start)*1000)
        if spec['operation'] == 'check':
            return dict(result, ok=True, firmware=robot.get('software_version'), robot_control_requests_sent=0)
        source, command, landing, motor, angle, motor_type = PROFILES[spec['target']]
        before = read_rpc('GetMcAction')['info']
        if before.get('action_desc') != source or before.get('status', {}).get('value') != 100:
            raise RuntimeError('Robot not in the exact stable source mode; no transform sent')
        source_tag = 'qiyuan-t1-v2.4.1-' + spec['request_id']
        request = PlayAnimation.Request()
        request.animation_id = ANIMATION_ID
        request.interrupt = False
        request.token.source = source_tag
        # Reset bounded cursors immediately before the sole mutation.
        task_log, servo_log = LogCursor(TASK_LOG), LogCursor(SERVO_LOG)
        started = time.monotonic()
        result.update(submitted=True, request_source=source_tag, robot_control_requests_sent=1)
        future = client.call_async(request)
        if runtime is None:
            rclpy.spin_until_future_complete(node, future, timeout_sec=RECEIPT_TIMEOUT_SECONDS)
        else:
            runtime.wait(future, RECEIPT_TIMEOUT_SECONDS)
        result['phase_timing_ms']['receipt_wait'] = round((time.monotonic() - started) * 1000)
        if not future.done():
            raise RuntimeError('Native transform receipt unknown; do not retry or issue a separate servo command')
        receipt = message_to_ordereddict(future.result())
        result['receipt'] = receipt
        if not validate_receipt(receipt):
            raise RuntimeError('Native transform rejected: ' + json.dumps(receipt, ensure_ascii=False))
        result['accepted'] = True
        deadline = started + TASK_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            state = read_rpc('GetMcAction')['info']
            result['reported_state'] = state
            if state.get('action_desc') not in (source, command, landing):
                raise RuntimeError('External control or protective mode interrupted transform: ' + str(state.get('action_desc')))
            proof = evidence(task_log.read(), servo_log.read(), spec['target'], source_tag)
            result['evidence'] = proof
            body_done = state.get('action_desc') == landing and state.get('status', {}).get('value') == 100
            result['body_completed'] = body_done
            if body_done and proof['completed']:
                return dict(result, ok=True, completed=True, elapsed_seconds=round(time.monotonic()-started,3),
                            head_camera={'accepted': True, 'servo_arrival_reported': True,
                                         'physical_position_confirmed': False, 'position_degrees': angle,
                                         'speed_steps_per_second': proof['speed_steps_per_second'],
                                         'managed_by': 'robot_native_task', 'additional_servo_requests_sent': 0})
            time.sleep(.15)
        raise RuntimeError(f'Native body/camera completion not fully confirmed within {TASK_TIMEOUT_SECONDS} seconds; do not replay')
    except Exception as error:
        return dict(result, ok=False, error=str(error))
    finally:
        cleanup_start = time.monotonic()
        # Cleanup must not erase a submitted/accepted receipt or invite replay.
        try:
            if runtime is None and node is not None:
                node.destroy_node()
            if runtime is None and ros is not None and ros.ok():
                ros.shutdown()
        except Exception:
            pass
        result['phase_timing_ms']['cleanup'] = round((time.monotonic()-cleanup_start)*1000)


if __name__ == '__main__':
    import sys
    try:
        output = main(json.loads(sys.argv[1]))
    except Exception as error:
        output = {'ok': False, 'error': str(error), 'submitted': False, 'automatic_retry': False}
    print(json.dumps(output, ensure_ascii=False), flush=True)
