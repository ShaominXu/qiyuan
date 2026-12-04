"""CLI-owned persistent ROS runtime, reached only through a private Unix socket."""
import concurrent.futures
import json
import os
from pathlib import Path
import queue
import socketserver
import sys
import threading
import time
import uuid

PROTOCOL = 1


class Runtime:
    def __init__(self):
        import rclpy
        from rclpy.executors import MultiThreadedExecutor
        self.ros = rclpy
        dds = Path('/robot/software/entry/cfg/develop/ros_dds_configuration.xml')
        if dds.is_file():
            os.environ.setdefault('FASTRTPS_DEFAULT_PROFILES_FILE', str(dds))
        self.context = rclpy.Context()
        rclpy.init(context=self.context, args=[], signal_handler_options=rclpy.signals.SignalHandlerOptions.NO)
        self.node = rclpy.create_node('prime_session_' + uuid.uuid4().hex[:12], context=self.context)
        self.executor = MultiThreadedExecutor(num_threads=2, context=self.context)
        self.executor.add_node(self.node)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True)
        self.thread.start()
        self.clients = {}
        self.lock = threading.Lock()
        self.subscriptions = {}
        self.sequence = 0
        self.voice_subscription = None

    def client(self, kind, name):
        with self.lock:
            if name not in self.clients:
                self.clients[name] = self.node.create_client(kind, name)
            return self.clients[name]

    def wait(self, future, timeout):
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        done.wait(timeout)

    def voice_open(self, spec):
        from aimdk_msgs.msg import AsrResult
        from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
        activate = spec.get('activate', False)
        with self.lock:
            if activate and any(v['activate'] for v in self.subscriptions.values()):
                raise RuntimeError('已有本控制端问答窗口，未重复开启语音交互')
            if self.voice_subscription is None:
                def emit(message):
                    with self.lock:
                        self.sequence += 1
                        for identifier, entry in self.subscriptions.items():
                            if entry['listening'] and (entry['all'] or message.is_final and message.text.strip()):
                                value = {'text': message.text, 'event_id': message.event_id, 'language': message.language,
                                         'is_final': message.is_final, 'sequence': self.sequence, 'capture_id': identifier}
                                try:
                                    entry['events'].put_nowait(value)
                                except queue.Full:
                                    entry['overflow'] = True
                qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)
                self.voice_subscription = self.node.create_subscription(AsrResult, '/aima/agent/asr_result', emit, qos)
            identifier = uuid.uuid4().hex
            self.subscriptions[identifier] = {'activate': activate, 'listening': not activate, 'all': spec.get('all', False),
                                              'events': queue.Queue(maxsize=128), 'overflow': False, 'touched': time.monotonic()}
        try:
            deadline = time.monotonic() + 30
            if activate:
                from aimdk_msgs.srv import StartVoiceInteraction
                client = self.client(StartVoiceInteraction, '/aimdk_5Fmsgs/srv/StartVoiceInteraction')
                if not client.wait_for_service(timeout_sec=8):
                    raise RuntimeError('StartVoiceInteraction 不可用')
            while not self.node.count_publishers('/aima/agent/asr_result'):
                if time.monotonic() >= deadline:
                    raise RuntimeError('ASR publisher 未就绪')
                time.sleep(.1)
            return {'subscription': identifier, 'event': 'ready'}
        except Exception:
            with self.lock:
                self.subscriptions.pop(identifier, None)
            raise

    def voice(self, action, value):
        identifier = value['subscription']
        with self.lock:
            entry = self.subscriptions.get(identifier)
            if not entry:
                raise RuntimeError('语音订阅已失效')
            entry['touched'] = time.monotonic()
            if action == 'voice_close':
                self.subscriptions.pop(identifier)
                return {'closed': True}
        if action == 'voice_activate':
            with self.lock:
                if not entry['activate'] or entry['listening'] or entry.get('activation_submitted'):
                    raise RuntimeError('不能重复开启语音交互')
                entry['activation_submitted'] = True
            from aimdk_msgs.srv import StartVoiceInteraction
            request = StartVoiceInteraction.Request()
            request.source_app = 'prime-cli'
            request.start_wakeup = True
            client = self.client(StartVoiceInteraction, '/aimdk_5Fmsgs/srv/StartVoiceInteraction')
            future = client.call_async(request)
            self.wait(future, 8)
            response = future.result() if future.done() else None
            if response is None or response.header.header.code or response.header.status.value not in (0, 1):
                raise RuntimeError('StartVoiceInteraction 回执未成功；不重发')
            with self.lock:
                entry['listening'] = True
            return {'event': 'activated'}
        events = []
        try:
            events.append(entry['events'].get(timeout=1))
        except queue.Empty:
            pass
        while len(events) < 128:
            try:
                events.append(entry['events'].get_nowait())
            except queue.Empty:
                break
        if entry['overflow']:
            raise RuntimeError('ASR stream_gap：消费者过慢，事件缓冲已溢出')
        return {'events': events}

    def close(self):
        self.executor.shutdown(timeout_sec=2)
        self.node.destroy_node()
        self.context.shutdown()


class Agent:
    def __init__(self, root, model, serial):
        self.root, self.model, self.serial = root, model, serial
        self.instance = uuid.uuid4().hex
        self.runtime = None
        self.lock = threading.Lock()
        self.esr_lock = threading.Lock()
        self.last_used = time.monotonic()
        self.active = 0
        self.ros_init_count = 0

    def ros(self):
        with self.lock:
            if self.runtime is None:
                self.runtime = Runtime()
                self.ros_init_count += 1
            return self.runtime

    def execute(self, action, spec):
        self.last_used = time.monotonic()
        if action == 'agent_status':
            return {'instance_id': self.instance, 'ros_init_count': self.ros_init_count,
                    'clients': list(self.runtime.clients) if self.runtime else [], 'subscriptions': len(self.runtime.subscriptions) if self.runtime else 0}
        if action == 't1_motion_profile':
            if self.model != 'T1':
                raise ValueError('T1 活动规则检查仅支持 T1')
            from t1_motion_profile_remote import inspect
            return inspect()
        if action == 't1_speech_resource':
            if self.model != 'T1':
                raise ValueError('T1 上肢资源检查仅支持 T1')
            from t1_speech_resource_remote import inspect
            return inspect(spec.get('motion_id', 2024))
        if action == 'native_transform':
            if self.model != 'T1':
                raise ValueError('变形只支持 T1')
            from native_transform_remote import main
            spec = dict(spec, serial=self.serial, robot_identity={'series': self.model, 'sn': self.serial}, request_id=uuid.uuid4().hex[:16])
            if spec.get('target') not in ('biped', 'quadruped') or spec.get('operation') not in ('run', 'check'):
                raise ValueError('Invalid transform request')
            return main(spec, runtime=self.ros())
        if action == 'head_servo':
            if self.model != 'T1':
                raise ValueError('Servo 只支持 T1')
            from session_servo_remote import align
            return align(dict(spec, serial=self.serial), self.ros())
        if action == 'voice_open':
            return self.ros().voice_open(spec)
        if action in ('voice_events', 'voice_activate', 'voice_close'):
            return self.ros().voice(action, spec)
        if action in ('esr_prepare', 'esr_capture', 'esr_cleanup'):
            if self.model != 'Q1':
                raise ValueError('ESR 只支持 Q1')
            import q1_esr_manager as manager
            # Coordinate with older manager launchers using the same kernel lock.
            import fcntl
            manager.ROOT.mkdir(mode=0o700, exist_ok=True)
            with self.esr_lock, (manager.ROOT / 'q1-esr.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if manager.SERVICE.is_symlink() or manager.SERVICE.exists() and not manager.OWNER.is_file():
                    raise RuntimeError('ESR directory is not owned by Prime CLI')
                if action == 'esr_prepare':
                    import base64
                    sources = {name: base64.b64encode((self.root / name).read_bytes()).decode() for name in ('q1_esr_service.py', 'q1_esr_stream_probe.py')}
                    return manager.ensure(sources)
                if action == 'esr_cleanup':
                    import shutil
                    try:
                        manager.request('stop')
                    except (FileNotFoundError, ConnectionRefusedError):
                        manager.SOCKET.unlink(missing_ok=True)
                    deadline = time.monotonic() + 8
                    while manager.SOCKET.exists():
                        if time.monotonic() > deadline:
                            raise RuntimeError('ESR 退出超时')
                        time.sleep(.1)
                    removed = manager.SERVICE.exists()
                    if removed:
                        shutil.rmtree(manager.SERVICE)
                    return {'removed': removed}
                seconds = spec['seconds']
                if type(seconds) is not int or not 1 <= seconds <= 60:
                    raise ValueError('Invalid capture duration')
                return manager.request('capture', timeout=seconds + 12, seconds=seconds)
        raise ValueError('Unknown Agent action')


def serve(root, model, serial):
    agent = Agent(root, model, serial)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=8)
    slots = threading.BoundedSemaphore(16)
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            writer = threading.Lock()
            alive = threading.Event(); alive.set()
            hello = {'protocol': PROTOCOL, 'pid': os.getpid(), 'instance_id': agent.instance, 'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                     'model': model, 'serial': serial}
            self.wfile.write((json.dumps(hello) + '\n').encode()); self.wfile.flush()
            def execute(request):
                with agent.lock:
                    agent.active += 1
                try:
                    result = agent.execute(request['action'], request.get('input') or {})
                    value = {'id': request['id'], 'ok': True, 'result': result}
                except Exception as error:
                    value = {'id': request['id'], 'ok': False, 'error': str(error)}
                finally:
                    with agent.lock:
                        agent.active -= 1
                    slots.release()
                if alive.is_set():
                    try:
                        with writer:
                            self.wfile.write((json.dumps(value, ensure_ascii=False) + '\n').encode()); self.wfile.flush()
                    except OSError:
                        alive.clear()
            try:
                while True:
                    line = self.rfile.readline(1048577)
                    if not line:
                        break
                    if len(line) > 1048576:
                        raise ValueError('Request too large')
                    request = json.loads(line)
                    if not slots.acquire(blocking=False):
                        with writer:
                            self.wfile.write((json.dumps({'id': request['id'], 'ok': False, 'error': 'Agent busy'}) + '\n').encode()); self.wfile.flush()
                        continue
                    pool.submit(execute, request)
            finally:
                alive.clear()
    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True
    socket = root / 'agent.sock'
    socket.unlink(missing_ok=True)
    with Server(str(socket), Handler) as server:
        os.chmod(socket, 0o600)
        def idle():
            while True:
                time.sleep(2)
                if agent.runtime:
                    with agent.runtime.lock:
                        expired = [key for key, entry in agent.runtime.subscriptions.items() if time.monotonic() - entry['touched'] > 15]
                        for key in expired:
                            agent.runtime.subscriptions.pop(key)
                if agent.active == 0 and time.monotonic() - agent.last_used > 1800:
                    server.shutdown()
                    return
        threading.Thread(target=idle, daemon=True).start()
        try:
            server.serve_forever(poll_interval=.2)
        finally:
            pool.shutdown(wait=True)
            if agent.runtime:
                agent.runtime.close()
            socket.unlink(missing_ok=True)


if __name__ == '__main__':
    root = Path(__file__).resolve().parent
    import fcntl
    with (root / 'owner.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        serve(root, sys.argv[1], sys.argv[2])
