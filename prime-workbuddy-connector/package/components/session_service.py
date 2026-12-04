"""One detached, authenticated session owner per configuration profile."""
import concurrent.futures
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import threading
import time
import uuid

from session_client import PROTOCOL, configuration, startup_lock, secure_directory
from suite_common import HOST, MODEL, SERIAL, SETTINGS, atomic_json
import ssh_transport

RPC_COMMON = {'GetRobotState', 'GetMcAction', 'GetCurrentInputSource', 'GetNetworkState', 'GetWifiState',
              'GetRobotRuntimeModel', 'GetVolume', 'GetMute', 'PlayTts', 'SetMcAction', 'SetMcPresetMotion',
              'GetMotionList', 'GetMcPresetMotionState', 'PlayMove'}
RPC_T1 = {'SetMcInputSource', 'SetServo', 'GetMcMotions'}


class AgentConnection:
    def __init__(self):
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.pending_lock = threading.Lock()
        self.pending = {}
        self.channel = None
        self.generation = 0
        self.hello = None

    def attach(self):
        with self.lock:
            if self.channel and not self.channel.closed:
                return
            from session_agent_bootstrap import bootstrap_command, bundle
            ssh = ssh_transport.connect()
            stdin, stdout, stderr = ssh.exec_command(bootstrap_command(), timeout=120)
            stdin.write(json.dumps(bundle()) + '\n'); stdin.flush()
            hello = json.loads(stdout.readline(65537))
            if hello.get('protocol') != PROTOCOL or hello.get('model') != MODEL or hello.get('serial') != SERIAL:
                stdin.channel.close()
                raise RuntimeError('Agent 协议或身份不匹配')
            self.channel, self.stdin = stdin.channel, stdin
            self.hello = hello
            self.generation += 1
            generation = self.generation
            def drain_errors():
                for _ in stderr:
                    pass
            threading.Thread(target=drain_errors, daemon=True).start()
            def reader():
                try:
                    for line in stdout:
                        if len(line) > 4 * 1024 * 1024:
                            raise RuntimeError('Agent 回执过大')
                        value = json.loads(line)
                        with self.pending_lock:
                            pending = self.pending.get((generation, value.get('id')))
                        if pending:
                            pending['value'] = value
                            pending['event'].set()
                except Exception:
                    pass
                finally:
                    stdin.channel.close()
                    with self.pending_lock:
                        for (gen, _), pending in self.pending.items():
                            if gen == generation:
                                pending['event'].set()
            threading.Thread(target=reader, daemon=True).start()

    def call(self, action, value=None, timeout=120):
        self.attach()
        identifier = uuid.uuid4().hex
        pending = {'event': threading.Event()}
        with self.pending_lock:
            generation = self.generation
            self.pending[(generation, identifier)] = pending
        try:
            with self.write_lock:
                if generation != self.generation or self.channel.closed:
                    raise RuntimeError('Agent 通道已断开，未重发')
                self.stdin.write(json.dumps({'id': identifier, 'action': action, 'input': value}) + '\n')
                self.stdin.flush()
            if not pending['event'].wait(timeout) or 'value' not in pending:
                raise RuntimeError('Agent 回执未知，不自动重发')
            response = pending['value']
            if not response.get('ok'):
                raise RuntimeError(response.get('error', 'Agent 调用失败'))
            return response['result']
        finally:
            with self.pending_lock:
                self.pending.pop((generation, identifier), None)

    def close(self):
        if self.channel:
            self.channel.close()


class Service:
    def __init__(self, directory, fingerprint):
        self.directory = directory
        self.fingerprint = fingerprint
        self.instance = secrets.token_hex(24)
        self.token = secrets.token_hex(32)
        self.started = time.time()
        self.last_used = time.monotonic()
        self.active = 0
        self.channels = 0
        self.stopping = False
        self.lock = threading.RLock()
        self.resources = {name: threading.Lock() for name in ('motion', 'speaker')}
        self.slots = threading.BoundedSemaphore(16)
        self.agent = AgentConnection()
        self.db = sqlite3.connect(directory / 'operations.sqlite', check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, hash TEXT, state TEXT, receipt TEXT, created REAL)')
        self.db.execute("UPDATE operations SET state='UNKNOWN', receipt=? WHERE state='DISPATCHING'",
                        (json.dumps({'ok': False, 'error': 'Session 进程中断，原操作结果未知；不重发'}),))
        self.db.commit()

    def status(self):
        with self.lock:
            transport = ssh_transport._client.get_transport() if ssh_transport._client else None
            return {'running': True, 'pid': os.getpid(), 'instance_id': self.instance, 'protocol': PROTOCOL,
                    'fingerprint': self.fingerprint, 'host': HOST, 'model': MODEL, 'serial': SERIAL,
                    'state': 'DRAINING' if self.stopping else 'READY' if transport and transport.is_active() else 'DISCONNECTED',
                    'active_channels': self.channels + ssh_transport.active_forwards, 'active_operations': self.active, 'started_at': self.started,
                    'agent': self.agent.hello, 'ssh_connect_count': ssh_transport.connection_count,
                    'agent_attach_count': self.agent.generation}

    def rpc(self, value):
        service = value['service_type']
        if service not in RPC_COMMON | (RPC_T1 if MODEL == 'T1' else set()):
            raise ValueError('不支持该 RPC 服务')
        if service == 'GetRobotState' and not value.get('payload'):
            return {'code': 1000, 'data': ssh_transport.connection_identity(refresh=True)}
        canonical = service.startswith('Get') or service == 'PlayMove'
        body = {'service_name': '/aimdk_5Fmsgs/srv/' + service if canonical else service,
                'service_type': service, 'data': json.dumps(value.get('payload', {}))}
        client = ssh_transport.rpc_client(ssh_transport.connect())
        try:
            client.request('POST', '/rpc/interface.ProductionTesterSrv/Call', json.dumps(body),
                           {'Content-Type': 'application/json', 'Timeout': '20s' if service.startswith('Get') else '5s'})
            reply = client.getresponse()
            raw = reply.read(1048577)
            if reply.status != 200 or len(raw) > 1048576:
                raise RuntimeError('机器人 RPC 回执异常，不重发')
            return json.loads(raw)
        finally:
            client.close()

    def dispatch(self, action, value):
        if action == 'identity':
            from suite_common import sanitize
            if type(value.get('refresh', False)) is not bool:
                raise ValueError('Invalid identity refresh')
            return sanitize(ssh_transport.connection_identity(refresh=value.get('refresh', False)))
        if action == 'ready':
            ssh_transport.connect()
            return self.status()
        if action == 'endpoint':
            port = value['port']
            if type(port) is not int or port not in ssh_transport.PORTS:
                raise ValueError('不支持该转发端口')
            ssh_transport.connect()
            return {'host': '127.0.0.1', 'port': ssh_transport.forward_port(port)}
        if action == 'video_endpoint':
            from video_broker_state import camera_port
            return {'host': '127.0.0.1', 'port': camera_port()}
        if action == 'rpc':
            return self.rpc(value)
        if action == 'native':
            if MODEL != 'Q1':
                raise ValueError('Q1 原生组件只支持 Q1')
            from q1_native import execute
            return execute(value['kind'], value.get('args', {}))
        if action == 'q1_speech_resource':
            from q1_speech_resource import inspect
            return inspect(ssh_transport.connect(), (value or {}).get('variant', 'A'))
        if action in ('t1_motion_profile', 't1_speech_resource', 'native_transform', 'head_servo', 'voice_open', 'voice_events', 'voice_activate', 'voice_close',
                      'esr_prepare', 'esr_capture', 'esr_cleanup', 'agent_status'):
            return self.agent.call(action, value)
        raise ValueError('不支持该 Session 操作')

    def operation(self, spec):
        identifier = spec.get('request_id')
        try:
            uuid.UUID(identifier)
        except (ValueError, TypeError, AttributeError):
            raise ValueError('Invalid request_id')
        timeout = spec.get('timeout', 120)
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 300:
            raise ValueError('Invalid operation timeout')
        action = spec.get('action')
        value = spec.get('input') or {}
        if not isinstance(action, str) or not isinstance(value, dict):
            raise ValueError('Invalid operation')
        if action == 'rpc' and not isinstance(value.get('service_type'), str):
            raise ValueError('Invalid RPC operation')
        deadline = time.monotonic() + timeout
        digest = hashlib.sha256(json.dumps([spec.get('action'), spec.get('input')], sort_keys=True).encode()).hexdigest()
        with self.lock:
            old = self.db.execute('SELECT hash,state,receipt FROM operations WHERE id=?', (identifier,)).fetchone()
            if old:
                if old[0] != digest:
                    raise ValueError('同一 request_id 的参数不一致')
                return json.loads(old[2]) if old[2] else {'ok': False, 'state': old[1], 'error': '原请求仍在执行；请查询状态', 'request_id': identifier}
            if self.stopping or not self.slots.acquire(blocking=False):
                raise RuntimeError('Session 正在退出或请求队列已满；未提交')
            self.active += 1
            self.last_used = time.monotonic()
            self.db.execute('INSERT INTO operations VALUES (?,?,?,?,?)', (identifier, digest, 'DISPATCHING', None, time.time()))
            self.db.commit()
        resource = None
        action, value = spec['action'], spec.get('input') or {}
        if action in ('native_transform', 'head_servo') or (action == 'native' and value.get('kind') in ('action', 'turn', 'move', 'stop')):
            resource = self.resources['motion']
        elif action == 'rpc' and not value['service_type'].startswith('Get'):
            resource = self.resources['speaker' if value['service_type'] == 'PlayTts' else 'motion']
        acquired = False
        try:
            if resource:
                acquired = resource.acquire(timeout=max(0, deadline - time.monotonic()))
                if not acquired:
                    raise TimeoutError('排队超时，未提交')
            if time.monotonic() >= deadline:
                raise TimeoutError('请求已过期，未提交')
            result = self.dispatch(action, value)
            receipt = {'ok': True, 'result': result, 'request_id': identifier, 'state': 'RETURNED'}
        except Exception as error:
            receipt = {'ok': False, 'error': str(error), 'request_id': identifier, 'state': 'UNKNOWN', 'automatic_retry': False}
        finally:
            if acquired:
                resource.release()
            with self.lock:
                self.db.execute('UPDATE operations SET state=?,receipt=? WHERE id=?',
                                (receipt['state'], json.dumps(receipt, ensure_ascii=False), identifier))
                self.db.commit()
                self.active -= 1
                self.last_used = time.monotonic()
                self.slots.release()
        return receipt


def handler(service):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def log_message(self, *_):
            pass
        def respond(self, code, value):
            raw = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass  # Client disconnect cannot erase a committed receipt.
        def authorized(self):
            return hmac.compare_digest(self.headers.get('X-Session-Token', ''), service.token) and hmac.compare_digest(self.headers.get('X-Session-Instance', ''), service.instance)
        def do_GET(self):
            if not self.authorized():
                return self.respond(403, {'error': 'Invalid local session'})
            if self.path in ('/v1/health', '/v1/session'):
                value = service.status()
                if self.path == '/v1/session' and service.agent.hello:
                    try:
                        value['agent_runtime'] = service.agent.call('agent_status', timeout=5)
                    except Exception as error:
                        value['agent_error'] = str(error)
                return self.respond(200, value)
            if self.path.startswith('/v1/operations/'):
                with service.lock:
                    old = service.db.execute('SELECT state,receipt FROM operations WHERE id=?', (self.path.rsplit('/', 1)[-1],)).fetchone()
                return self.respond(200 if old else 404, json.loads(old[1]) if old and old[1] else {'state': old[0] if old else 'NOT_FOUND'})
            self.respond(404, {'error': 'Not found'})
        def do_POST(self):
            if not self.authorized():
                return self.respond(403, {'error': 'Invalid local session'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 <= length <= 1048576:
                    raise ValueError('Request too large')
                self.connection.settimeout(5)
                value = json.loads(self.rfile.read(length)) if length else {}
                if self.path == '/v1/operations':
                    return self.respond(200, service.operation(value))
                if self.path == '/v1/session/stop':
                    with service.lock:
                        if service.active or service.channels or ssh_transport.active_forwards:
                            return self.respond(409, {'error': '仍有在途操作，未关闭 session'})
                        service.stopping = True
                    self.respond(200, {'ok': True, 'stopped': True})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return
                self.respond(404, {'error': 'Not found'})
            except Exception as error:
                self.respond(400, {'error': str(error)})
    return Handler


def main():
    _, _, directory, fingerprint = configuration()
    secure_directory(directory)
    # The lifetime lock uses a different inode from the launcher's startup lock.
    with startup_lock(directory / 'owner', timeout=.1):
        service = Service(directory, fingerprint)
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(service))
        server.daemon_threads = True
        from session_channels import bridge_server
        channels = bridge_server(service)
        threading.Thread(target=channels.serve_forever, daemon=True).start()
        manifest = directory / 'manifest.json'
        atomic_json(manifest, {'protocol': PROTOCOL, 'port': server.server_port, 'channel_port': channels.server_address[1], 'token': service.token,
                              'instance_id': service.instance, 'pid': os.getpid(), 'fingerprint': fingerprint})
        os.chmod(directory, 0o700)
        os.chmod(directory / 'operations.sqlite', 0o600)
        def stop(_signum, _frame):
            service.stopping = True
            threading.Thread(target=server.shutdown, daemon=True).start()
        signal.signal(signal.SIGTERM, stop)
        def idle():
            while not service.stopping:
                time.sleep(1)
                if service.active == 0 and service.channels == 0 and ssh_transport.active_forwards == 0 and time.monotonic() - service.last_used > SETTINGS.get('session_idle_seconds', 1800):
                    service.stopping = True
                    server.shutdown()
                    return
        threading.Thread(target=idle, daemon=True).start()
        def health_probe():
            while not service.stopping:
                time.sleep(15)
                candidate = ssh_transport._client
                if not candidate:
                    continue
                try:
                    # A real reply detects half-open connections; keepalive alone
                    # does not prove the robot is still reachable.
                    ssh_transport.verify_identity(candidate)
                except Exception:
                    with ssh_transport._lock:
                        if ssh_transport._client is candidate:
                            candidate.close()
                            ssh_transport._client = None
                    # The next new request reconnects. Never replay in-flight work.
        threading.Thread(target=health_probe, daemon=True).start()
        try:
            server.serve_forever(poll_interval=.2)
        finally:
            service.stopping = True
            deadline = time.monotonic() + 300
            while service.active and time.monotonic() < deadline:
                time.sleep(.05)
            channels.shutdown()
            channels.server_close()
            service.agent.close()
            ssh_transport.close()
            server.server_close()
            try:
                if json.loads(manifest.read_text())['instance_id'] == service.instance:
                    manifest.unlink()
            except (OSError, ValueError):
                pass
            service.db.close()


if __name__ == '__main__':
    main()
