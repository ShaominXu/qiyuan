"""Runs in memory on the robot. All ROS operations stay on the main thread."""
import json
import math
import queue
import signal
import sys
import threading
import time
import uuid

import rclpy
from rclpy.qos import qos_profile_sensor_data
from nav_msgs.msg import Odometry
from aimdk_msgs.msg import McLocomotionVelocity
from aimdk_msgs.srv import GetMcAction, GetCurrentInputSource, SetMcAction, SetMcInputSource
from policy import NAMES, path, validate


def emit(event, **values):
    print(json.dumps(dict(event=event, **values)), flush=True)


class Stopped(Exception):
    pass


class Worker:
    def __init__(self):
        rclpy.init()
        self.node = rclpy.create_node('qiyuan_console_' + uuid.uuid4().hex[:8])
        self.clients = {cls: self.node.create_client(cls, '/aimdk_5Fmsgs/srv/' + cls.__name__)
                        for cls in (GetMcAction, GetCurrentInputSource, SetMcAction, SetMcInputSource)}
        self.publisher = self.node.create_publisher(McLocomotionVelocity, '/aima/mc/locomotion/velocity', 10)
        self.subscription = self.node.create_subscription(Odometry, '/odom_torso', self.odom, qos_profile_sensor_data)
        self.commands = queue.Queue()
        self.cancel = threading.Event()
        self.closed = threading.Event()
        self.lease = time.monotonic()
        self.feedback = dict(last=0, count=0, yaw=None, angle=0., error=None)
        self.source = 'qiyuan_console_' + uuid.uuid4().hex[:12]
        self.latest_state = None
        self.state_future = None
        self.state_sent = 0
        self.state_time = 0
        self.telemetry_time = 0
        self.busy = False
        self.hold_id = None
        self.hold_time = 0
        threading.Thread(target=self.read_input, daemon=True).start()

    def read_input(self):
        try:
            for line in sys.stdin:
                message = json.loads(line)
                if message.get('type') == 'heartbeat':
                    self.lease = time.monotonic()
                elif message.get('type') == 'stop':
                    self.cancel.set()
                elif message.get('type') == 'hold' and message.get('id') == self.hold_id:
                    self.hold_time = time.monotonic()
                elif message.get('type') == 'command':
                    self.cancel.clear()
                    self.hold_id = message['id']
                    self.hold_time = time.monotonic()
                    self.commands.put(message)
        finally:
            self.cancel.set()
            self.closed.set()

    def odom(self, msg):
        f = self.feedback
        stamp = (msg.header.stamp.sec, msg.header.stamp.nanosec)
        if stamp == f.get('stamp'):
            return
        q = msg.pose.pose.orientation
        norm = q.x*q.x + q.y*q.y + q.z*q.z + q.w*q.w
        if not math.isfinite(norm) or not .95 < norm < 1.05:
            f['error'] = '姿态反馈无效'
            return
        yaw = math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
        roll = math.atan2(2*(q.w*q.x+q.y*q.z), 1-2*(q.x*q.x+q.y*q.y))
        pitch = math.asin(max(-1., min(1., 2*(q.w*q.y-q.z*q.x))))
        if max(abs(roll), abs(pitch)) > .35:
            f['error'] = '机身倾斜超出转向限制'
        if f['yaw'] is not None:
            delta = math.atan2(math.sin(yaw-f['yaw']), math.cos(yaw-f['yaw']))
            if abs(delta) > .15:
                f['error'] = '角度反馈发生跳变'
            f['angle'] += delta
        p = msg.pose.pose.position
        f.update(stamp=stamp, last=time.monotonic(), count=f['count']+1, yaw=yaw,
                 xy=(p.x, p.y), omega=msg.twist.twist.angular.z)

    def state_value(self, response):
        if response.header.code != 0:
            raise RuntimeError('无法读取运动模式')
        value = dict(value=response.info.current_action.value, name=response.info.action_desc,
                     status=response.info.status.value)
        self.latest_state = value
        self.state_time = time.monotonic()
        emit('state', state=value)
        return value

    def pump(self, seconds=.02):
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            rclpy.spin_once(self.node, timeout_sec=.01)
            now = time.monotonic()
            if self.state_future is not None and self.state_future.done():
                try:
                    self.state_value(self.state_future.result())
                except Exception as exc:
                    emit('warning', message=str(exc))
                self.state_future = None
            if self.state_future is not None and now-self.state_sent > 3:
                self.state_future.cancel()
                self.state_future = None
            if self.state_future is None and now-self.state_sent > 1:
                self.state_future = self.clients[GetMcAction].call_async(GetMcAction.Request())
                self.state_sent = now
            if now-self.telemetry_time > .25:
                f = self.feedback
                emit('telemetry', yaw=round(math.degrees(f['yaw']), 1) if f['yaw'] is not None else None,
                     feedback_age=round(now-f['last'], 2) if f['last'] else None,
                     angular_velocity=round(f.get('omega', 0), 3), state_age=round(now-self.state_time, 2))
                self.telemetry_time = now

    def guard(self):
        if self.cancel.is_set() or self.closed.is_set():
            raise Stopped('已收到停止请求；不再发送后续动作')
        if time.monotonic()-self.lease > 1.5:
            raise Stopped('控制连接心跳中断，已停止发送动作')

    def call(self, cls, request, check=False):
        client = self.clients[cls]
        if not client.wait_for_service(timeout_sec=3):
            raise RuntimeError('服务不可用：' + cls.__name__)
        future = client.call_async(request)
        until = time.monotonic()+4
        while not future.done() and time.monotonic() < until:
            if check:
                self.guard()
            self.pump()
        if not future.done() or future.result() is None:
            raise RuntimeError('服务响应超时；不会重试动作：' + cls.__name__)
        return future.result()

    def state(self):
        return self.state_value(self.call(GetMcAction, GetMcAction.Request()))

    def switch(self, action, target):
        self.guard()
        previous = self.state()['value']
        req = SetMcAction.Request()
        req.header.stamp = self.node.get_clock().now().to_msg()
        req.source = self.source
        req.command.action.value = action
        req.command.action_desc = NAMES[action]
        response = self.call(SetMcAction, req).response
        status = getattr(response, 'status', None)
        if status is None:
            status = getattr(response, 'state', None)
        if response.header.code != 0 or status is None or status.value != 1:
            raise RuntimeError('机器人拒绝姿态切换：' + str(response))
        emit('progress', message='正在切换姿态', target=NAMES[target])
        deadline, stable = time.monotonic()+35, 0
        while time.monotonic() < deadline:
            self.guard()
            state = self.state()
            if state['value'] not in (previous, action, target):
                raise RuntimeError('机器人进入非预期模式，已取消后续步骤')
            stable = stable+1 if state['value'] == target and state['status'] == 100 else 0
            if stable >= 3:
                return
            self.pump(.4)
        raise RuntimeError('姿态切换未确认完成；未重发指令')

    def velocity(self, speed, forward=0.):
        msg = McLocomotionVelocity()
        msg.header.stamp = self.node.get_clock().now().to_msg()
        msg.source = self.source
        msg.angular_velocity = float(speed)
        msg.forward_velocity = float(forward)
        self.publisher.publish(msg)

    def move_guard(self):
        self.guard()
        if time.monotonic()-self.hold_time > .6:
            raise Stopped('按住信号已释放或中断，停止移动')

    def move(self, command):
        turning = command.get('action') == 'turn'
        if self.state()['value'] != 300:
            raise RuntimeError('前进后退需要双足站立模式')
        f = self.feedback
        f.update(error=None, yaw=None, count=0, angle=0.)
        until = time.monotonic()+.5
        while time.monotonic() < until:
            self.move_guard()
            self.pump()
        if f['count'] < 10 or time.monotonic()-f['last'] > .3 or f['error']:
            raise RuntimeError('里程计未就绪，未开始移动')
        registered = False
        distance = 0.
        try:
            registered = True
            self.input_source(1001)
            self.move_guard()
            active = self.call(GetCurrentInputSource, GetCurrentInputSource.Request())
            # This is a retained ownership snapshot, not proof of an active sender.
            # Never raise priority; verify actual ownership after the first packet.
            if active.response.header.code != 0:
                raise RuntimeError('无法查询控制源')
            start_xy, start_yaw = f['xy'], f['yaw']
            start = time.monotonic()
            next_check, report, future, sent = start+.3, 0, None, 0
            sign = 1 if command['direction'] in ('forward', 'left') else -1
            while time.monotonic()-start < 3:
                self.move_guard()
                now = time.monotonic()
                if f['error'] or now-f['last'] > .4:
                    raise RuntimeError(f['error'] or '位置反馈中断，已停止移动')
                distance = math.dist(start_xy, f['xy'])
                if turning and distance > .35:
                    raise RuntimeError('原地转向偏离起点，已停止')
                if not turning and distance >= .75:
                    break
                dx, dy = f['xy'][0]-start_xy[0], f['xy'][1]-start_xy[1]
                along = dx*math.cos(start_yaw)+dy*math.sin(start_yaw)
                lateral = -dx*math.sin(start_yaw)+dy*math.cos(start_yaw)
                if turning and sign*f['angle'] < -.15:
                    raise RuntimeError('转向方向异常，已停止')
                if not turning and (sign*along < -.12 or abs(lateral) > .25 or abs(f['angle']) > .35):
                    raise RuntimeError('移动方向或姿态偏离，已停止')
                if now-self.state_time > 3 or self.latest_state['value'] != 300 or self.latest_state['status'] != 100:
                    raise RuntimeError('双足模式变化或反馈超时')
                if future is not None:
                    if now-sent > 2:
                        raise RuntimeError('控制权反馈超时')
                    if future.done():
                        active = future.result()
                        if active.response.header.code != 0 or active.input_source.name != self.source:
                            raise Stopped('控制权已由其他控制源接管')
                        future = None
                if now >= next_check and future is None:
                    future = self.clients[GetCurrentInputSource].call_async(GetCurrentInputSource.Request())
                    sent, next_check = now, now+1
                self.velocity(.3*sign if turning else 0, forward=0 if turning else .25*sign)
                self.pump()
                if now-report > .25:
                    emit('progress', distance=round(distance, 2), degrees=round(abs(math.degrees(f['angle'])), 1), message=('正在左转' if sign > 0 else '正在右转') if turning else ('正在前进' if sign > 0 else '正在后退'))
                    report = now
            return dict(message='本次移动已达到限时或距离上限，请松开后重新按住', distance=round(distance, 2), degrees=round(abs(math.degrees(f['angle'])), 1))
        finally:
            if registered:
                until = time.monotonic()+1
                while time.monotonic() < until:
                    self.velocity(0)
                    self.pump()
                self.input_source(1003)
                if turning:
                    emit('velocity_stopped', degrees=round(math.degrees(f['angle']), 1))
                else:
                    emit('linear_stopped', distance=round(distance, 2))

    def input_source(self, action):
        req = SetMcInputSource.Request()
        req.request.header.stamp = self.node.get_clock().now().to_msg()
        req.action.value = action
        req.input_source.name = self.source
        if action == 1001:
            req.input_source.priority = 50  # Physical RC (80) always wins.
            req.input_source.timeout = 500
        result = self.call(SetMcInputSource, req).response
        if result.header.code != 0 or result.state.value not in (0, 1):
            raise RuntimeError('控制源操作失败：' + str(result))

    def turn(self, command):
        return self.move(command)

    def run(self):
        try:
            self.state()
        except Exception as exc:
            # Camera preview needs SSH, not a functioning motion service.
            # Motion remains locked until a fresh state is received.
            emit('warning', message='运动状态暂不可用，保持只读连接：'+str(exc))
        emit('ready')
        while not self.closed.is_set():
            self.pump(.05)
            try:
                request = self.commands.get_nowait()
            except queue.Empty:
                continue
            self.busy = True
            try:
                self.guard()
                command = validate(request)
                state = self.state()
                if state['status'] != 100:
                    raise RuntimeError('机器人尚在切换姿态')
                if command['action'] == 'turn':
                    result = self.turn(command)
                elif command['action'] == 'move':
                    result = self.move(command)
                else:
                    for action, target in path(command['action'], state['value']):
                        self.switch(action, target)
                    result = dict(message='姿态已确认', state=self.state())
                emit('done', id=request['id'], result=result)
            except Stopped as exc:
                emit('cancelled', id=request['id'], message=str(exc))
            except Exception as exc:
                emit('failed', id=request['id'], message=str(exc))
            finally:
                self.busy = False
        self.node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    worker = Worker()
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, lambda *_: (worker.cancel.set(), worker.closed.set()))
    try:
        worker.run()
    except Exception as exc:
        emit('fatal', message=str(exc))
        raise
