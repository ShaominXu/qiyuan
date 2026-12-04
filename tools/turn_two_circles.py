"""One-shot, odometry-limited turn for the robot's ROS 2 environment."""
import math
import signal
import time
import rclpy
from rclpy.qos import qos_profile_sensor_data
from nav_msgs.msg import Odometry
from aimdk_msgs.msg import McLocomotionVelocity
from aimdk_msgs.srv import GetMcAction, GetCurrentInputSource, SetMcInputSource

rclpy.init()
node = rclpy.create_node('sdk_two_circles')
source = 'sdk_two_circles_' + str(int(time.time()))
pub = node.create_publisher(McLocomotionVelocity, '/aima/mc/locomotion/velocity', 10)
clients = {t: node.create_client(t, '/aimdk_5Fmsgs/srv/' + t.__name__)
           for t in (GetMcAction, GetCurrentInputSource, SetMcInputSource)}
data = {'last': 0, 'yaw': None, 'angle': 0., 'count': 0, 'error': None}
registered = False

def odom(msg):
    q = msg.pose.pose.orientation
    stamp = (msg.header.stamp.sec, msg.header.stamp.nanosec)
    if stamp == data.get('stamp'):
        return
    norm = q.x*q.x + q.y*q.y + q.z*q.z + q.w*q.w
    if not 0.95 < norm < 1.05:
        data['error'] = 'Invalid orientation'
        return
    yaw = math.atan2(2*(q.w*q.z + q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
    roll = math.atan2(2*(q.w*q.x+q.y*q.z), 1-2*(q.x*q.x+q.y*q.y))
    pitch = math.asin(max(-1., min(1., 2*(q.w*q.y-q.z*q.x))))
    if max(abs(roll), abs(pitch)) > 0.35:
        data['error'] = 'Excessive body tilt'
    if data['yaw'] is not None:
        delta = math.atan2(math.sin(yaw-data['yaw']), math.cos(yaw-data['yaw']))
        if abs(delta) > 0.15:
            data['error'] = 'Orientation discontinuity'
        data['angle'] += delta
    p = msg.pose.pose.position
    data.update(last=time.monotonic(), yaw=yaw, stamp=stamp,
                xy=(p.x, p.y), count=data['count']+1, omega=msg.twist.twist.angular.z)

sub = node.create_subscription(Odometry, '/odom_torso', odom, qos_profile_sensor_data)

def call(kind, req):
    client = clients[kind]
    if not client.wait_for_service(timeout_sec=4):
        raise RuntimeError('Service unavailable: ' + kind.__name__)
    future = client.call_async(req)
    rclpy.spin_until_future_complete(node, future, timeout_sec=4)
    if not future.done() or future.result() is None:
        raise RuntimeError('Service timeout: ' + kind.__name__)
    return future.result()

def publish(speed):
    msg = McLocomotionVelocity()
    msg.header.stamp = node.get_clock().now().to_msg()
    msg.source = source
    msg.angular_velocity = speed
    pub.publish(msg)

def pump(seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        rclpy.spin_once(node, timeout_sec=0.01)

def valid_state(result):
    return result.header.code == 0 and result.info.current_action.value == 300 and result.info.status.value == 100

def interrupt(*_):
    raise KeyboardInterrupt()

for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(sig, interrupt)

try:
    state = call(GetMcAction, GetMcAction.Request())
    print('INITIAL_STATE', state, flush=True)
    if not valid_state(state):
        raise RuntimeError('Robot is not in stable biped WBC mode')
    pump(3)
    if data['count'] < 20 or time.monotonic()-data['last'] > 0.3 or data['error']:
        raise RuntimeError('Odometry unavailable or unhealthy: ' + str(data))
    req = SetMcInputSource.Request()
    req.request.header.stamp = node.get_clock().now().to_msg()
    req.action.value = 1001
    req.input_source.name = source
    req.input_source.priority = 50
    req.input_source.timeout = 500
    registered = True
    response = call(SetMcInputSource, req)
    print('REGISTER', response, flush=True)
    if response.response.header.code != 0 or response.response.state.value not in (0, 1):
        raise RuntimeError('Input source registration not confirmed')
    until = time.monotonic()+1.5
    while time.monotonic() < until:
        publish(0.)
        pump(0.02)
    active = call(GetCurrentInputSource, GetCurrentInputSource.Request())
    print('ACTIVE_SOURCE', active, flush=True)
    if active.response.header.code != 0 or active.input_source.name not in ('', source):
        raise RuntimeError('Another input source has control; no turn started')
    start_xy = data['xy']
    data['angle'] = 0.
    start = last_report = time.monotonic()
    next_check = start + 0.3
    pending = {}
    while data['angle'] < 4*math.pi-0.03:
        now = time.monotonic()
        if data['error'] or now-data['last'] > 0.4:
            raise RuntimeError('Feedback fault: ' + str(data['error']))
        if math.dist(start_xy, data['xy']) > 0.35:
            raise RuntimeError('Moved more than 35 cm from start')
        if now-start > 60 or data['angle'] < -0.15:
            raise RuntimeError('Turn time/direction limit reached')
        if now-start > 5 and data['angle'] < 0.1:
            raise RuntimeError('No measurable turn response')
        for kind, (future, sent) in list(pending.items()):
            if now-sent > 2:
                raise RuntimeError('Status feedback timeout')
            if future.done():
                result = future.result()
                if kind is GetMcAction and not valid_state(result):
                    raise RuntimeError('Biped mode changed')
                if kind is GetCurrentInputSource and (result.response.header.code != 0 or result.input_source.name != source):
                    raise RuntimeError('Control taken by another source')
                del pending[kind]
        if now >= next_check and not pending:
            for kind in (GetMcAction, GetCurrentInputSource):
                pending[kind] = (clients[kind].call_async(kind.Request()), now)
            next_check = now+1
        publish(0.3)
        pump(0.02)
        if now-last_report > 5:
            print('PROGRESS_DEG', round(math.degrees(data['angle']), 1), flush=True)
            last_report = now
    print('TARGET_REACHED', flush=True)
except BaseException as exc:
    print('STOP_REASON', repr(exc), flush=True)
finally:
    if registered:
        until = time.monotonic()+2
        while time.monotonic() < until:
            publish(0.)
            pump(0.02)
        print('FINAL_DEGREES', round(math.degrees(data['angle']), 2), 'YAW_RATE', data.get('omega'), flush=True)
        req = SetMcInputSource.Request()
        req.request.header.stamp = node.get_clock().now().to_msg()
        req.action.value = 1003
        req.input_source.name = source
        print('RELEASE', call(SetMcInputSource, req), flush=True)
    print('FINAL_STATE', call(GetMcAction, GetMcAction.Request()), flush=True)
    node.destroy_node()
    rclpy.shutdown()
