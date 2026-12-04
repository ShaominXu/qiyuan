import importlib.util
import io
import math
from pathlib import Path
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from policy import path, validate
from server import Console, Conflict, Handler


class PolicyTests(unittest.TestCase):
    def test_paths_follow_supported_edges(self):
        self.assertEqual(path('biped', 101), [(102, 102), (10, 300)])
        self.assertEqual(path('quadruped', 300), [(20, 102), (101, 101)])
        self.assertEqual(path('quadruped', 1), [(101, 101)])
        with self.assertRaises(ValueError):
            path('biped', 1)

    def test_invalid_commands_never_reach_robot(self):
        for angle in (True, -10, 0, 721, float('nan'), float('inf'), '720'):
            with self.subTest(angle=angle), self.assertRaises(ValueError):
                validate(dict(action='turn', degrees=angle))
        with self.assertRaises(ValueError):
            validate(dict(action='shell'))
        with self.assertRaises(ValueError):
            validate(dict(action='turn', direction='forward'))
        for direction in ('left', '', None):
            with self.assertRaises(ValueError):
                validate(dict(action='move', direction=direction))
        self.assertEqual(validate(dict(action='move', direction='forward', speed=10)), dict(action='move', direction='forward'))


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.c = Console()
        self.c.shutdown.set()
        self.c.connected = True
        self.c.last_state = time.monotonic()
        self.c.state = dict(value=300, status=100)
        self.messages = []
        self.c.send = self.messages.append
        self.body = dict(action='turn', direction='left', armed=True, owner='test_owner_123')

    def tearDown(self):
        self.c.camera.close()

    def test_serializes_commands(self):
        self.c.start(self.body)
        with self.assertRaises(Conflict):
            self.c.start(self.body)
        self.assertEqual(len(self.messages), 1)

    def test_requires_arm_and_fresh_state(self):
        with self.assertRaises(ValueError):
            self.c.start({**self.body, 'armed': False})
        self.c.last_state -= 10
        with self.assertRaises(Conflict):
            self.c.start(self.body)
        self.assertFalse(self.messages)

    def test_wrong_tab_cannot_renew_motion_lease(self):
        self.c.start(self.body)
        self.c.owner_heartbeat = 0
        self.c.heartbeat('other_tab')
        self.assertEqual(self.c.owner_heartbeat, 0)
        self.c.heartbeat('test_owner_123')
        self.assertGreater(self.c.owner_heartbeat, 0)

    def test_stop_preserves_job_until_robot_acknowledges(self):
        self.c.stream = io.StringIO()
        job = self.c.start(self.body)
        self.c.stop()
        self.assertEqual(self.c.job['status'], 'stopping')
        with self.assertRaises(Conflict):
            self.c.disconnect()
        self.c.receive(dict(event='cancelled', id=job['id'], message='stopped'))
        self.assertEqual(self.c.job['status'], 'cancelled')

    def test_rejects_cross_origin_and_dns_rebinding(self):
        handler = object.__new__(Handler)
        handler.server = types.SimpleNamespace(server_port=8765)
        for host, origin, expected in [('127.0.0.1:8765', 'http://127.0.0.1:8765', True),
                                      ('evil.example:8765', None, False),
                                      ('127.0.0.1:8765', 'https://evil.example', False)]:
            handler.headers = {'Host': host}
            if origin:
                handler.headers['Origin'] = origin
            self.assertEqual(handler.local_request(), expected)

    def test_hold_and_release_are_scoped_to_move_job_and_owner(self):
        job = self.c.start({**self.body, 'action': 'move', 'direction': 'forward'})
        self.c.stream = io.StringIO()
        self.c.hold('other_tab', job['id'])
        self.c.release('test_owner_123', 'old_job')
        self.assertEqual(len(self.messages), 1)
        self.c.hold('test_owner_123', job['id'])
        self.assertEqual(self.messages[-1]['type'], 'hold')
        self.c.release('test_owner_123', job['id'])
        self.assertEqual(self.c.job['status'], 'stopping')
        count = len(self.messages)
        self.c.hold('test_owner_123', job['id'])
        self.assertEqual(len(self.messages), count)


def load_worker():
    """Mock only ROS transport/types; test the actual motion loop and cleanup."""
    modules = {}
    for name in ('rclpy', 'rclpy.qos', 'nav_msgs', 'nav_msgs.msg', 'aimdk_msgs', 'aimdk_msgs.msg', 'aimdk_msgs.srv'):
        modules[name] = types.ModuleType(name)
    modules['rclpy.qos'].qos_profile_sensor_data = None
    modules['nav_msgs.msg'].Odometry = object
    modules['aimdk_msgs.msg'].McLocomotionVelocity = object
    for name in ('GetMcAction', 'GetCurrentInputSource', 'SetMcAction', 'SetMcInputSource'):
        setattr(modules['aimdk_msgs.srv'], name, type(name, (), {'Request': lambda: object()}))
    spec = importlib.util.spec_from_file_location('worker_under_test', Path(__file__).resolve().parents[1]/'robot_worker.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


class MotionTests(unittest.TestCase):
    def simulation(self, fault=None, direction='left', linear=False):
        module = load_worker()
        worker = object.__new__(module.Worker)
        clock = [100.]
        speed = [0.]
        sent, input_actions, events = [], [], []
        worker.source = 'test_control'
        worker.cancel, worker.closed = threading.Event(), threading.Event()
        worker.lease = clock[0]
        worker.hold_time = clock[0]
        worker.state_time = clock[0]
        worker.latest_state = dict(value=300, name='BIPED_LOCOMOTION_WBC', status=100)
        worker.state = lambda: worker.latest_state
        worker.feedback = dict(count=0, last=clock[0], error=None, yaw=0., angle=0., xy=(0.,0.), omega=0.)
        active = types.SimpleNamespace(response=types.SimpleNamespace(header=types.SimpleNamespace(code=0)), input_source=types.SimpleNamespace(name=worker.source))
        worker.call = lambda *_: active
        future = types.SimpleNamespace(done=lambda: True, result=lambda: active)
        worker.clients = {module.GetCurrentInputSource: types.SimpleNamespace(call_async=lambda *_: future)}
        worker.input_source = input_actions.append
        def publish(value, forward=0.):
            speed[0] = forward if linear else value
            sent.append(speed[0])
        worker.velocity = publish
        def pump(seconds=.02):
            clock[0] += seconds
            worker.feedback['yaw'] = 0.
            worker.feedback['count'] += max(1, int(seconds*50))
            worker.feedback['last'] = clock[0]
            if linear:
                worker.feedback['yaw'] = 0.
                worker.feedback['xy'] = (worker.feedback['xy'][0]+speed[0]*seconds, worker.feedback['xy'][1])
            else:
                worker.feedback['angle'] += speed[0]*seconds
            worker.feedback['omega'] = speed[0]
            worker.state_time = clock[0]
            if fault != 'lease' or not any(sent):
                worker.lease = clock[0]
            if fault != 'hold' or not any(sent):
                worker.hold_time = clock[0]
            if any(sent) and clock[0] > (101.5 if linear else 103):
                if fault == 'feedback':
                    worker.feedback['error'] = 'lost feedback'
                elif fault == 'cancel':
                    worker.cancel.set()
                elif fault == 'drift':
                    worker.feedback['xy'] = (0., .3) if linear else (1.,0.)
                elif fault == 'takeover':
                    active.input_source.name = 'rc'
        worker.pump = pump
        execute = (lambda: worker.move(dict(direction=direction))) if linear else (lambda: worker.turn(dict(action='turn', direction=direction)))
        with patch.object(module.time, 'monotonic', lambda: clock[0]), patch.object(module, 'emit', lambda event, **kw: events.append((event, kw))):
            if fault:
                with self.assertRaises(Exception):
                    execute()
                result = None
            else:
                result = execute()
        self.assertTrue(any(abs(v) > 0 for v in sent))
        self.assertEqual(sent[-1], 0.)
        self.assertEqual(input_actions, [1001, 1003])
        self.assertTrue(any(e[0] == ('linear_stopped' if linear else 'velocity_stopped') for e in events))
        if linear:
            self.assertTrue(all(v >= 0 for v in sent) if direction == 'forward' else all(v <= 0 for v in sent))
        return result

    def test_left_and_right_complete_and_release(self):
        for direction in ('left', 'right'):
            result = self.simulation(direction=direction)
            self.assertGreater(result['degrees'], 0)
            self.assertLess(result['degrees'], 55)

    def test_stop_feedback_loss_lease_loss_and_drift_send_zero(self):
        for fault in ('cancel', 'feedback', 'lease', 'drift'):
            with self.subTest(fault=fault):
                self.simulation(fault=fault)

    def test_forward_backward_are_bounded_and_release(self):
        for direction in ('forward', 'backward'):
            result = self.simulation(direction=direction, linear=True)
            self.assertLessEqual(result['distance'], .76)

    def test_move_release_feedback_disconnect_and_takeover_stop(self):
        for fault in ('cancel', 'feedback', 'lease', 'hold', 'drift', 'takeover'):
            with self.subTest(fault=fault):
                self.simulation(fault=fault, direction='forward', linear=True)


if __name__ == '__main__':
    unittest.main()
