"""Loopback-only web console with a single SSH/ROS command owner."""
import argparse
import base64
from collections import deque
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
from pathlib import Path
import re
import secrets
import shlex
import sys
import threading
import time
import uuid

from policy import validate
from camera import Camera

ROOT = Path(__file__).resolve().parent


class Conflict(Exception):
    pass


class Console:
    def __init__(self):
        self.lock = threading.RLock()
        self.send_lock = threading.Lock()
        self.client = self.stream = None
        self.connected = self.connecting = False
        self.state = self.telemetry = self.job = None
        self.events = deque(maxlen=100)
        self.counter = 0
        self.last_state = self.last_telemetry = 0
        self.owner_heartbeat = 0
        self.owner = None
        self.connection_id = None
        self.error = None
        self.host = '192.168.1.7'
        self.username = 'run'
        self.shutdown = threading.Event()
        self.camera = Camera()
        threading.Thread(target=self.watchdog, daemon=True).start()

    def log(self, message, level='info'):
        with self.lock:
            self.counter += 1
            self.events.append(dict(id=self.counter, time=time.time(), message=message, level=level))

    def snapshot(self):
        with self.lock:
            return dict(connected=self.connected, connecting=self.connecting,
                        host=self.host, username=self.username, error=self.error,
                        state=self.state, telemetry=self.telemetry, job=self.job,
                        state_age=round(time.monotonic()-self.last_state, 2) if self.last_state else None,
                        telemetry_age=round(time.monotonic()-self.last_telemetry, 2) if self.last_telemetry else None,
                        events=list(self.events))

    def send(self, message):
        with self.send_lock:
            stream = self.stream
            if stream is None:
                raise Conflict('机器人尚未连接')
            stream.write(json.dumps(message)+'\n')
            stream.flush()

    def connect(self, host, username, password):
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            raise ValueError('请输入局域网 IPv4 地址')
        if address.version != 4 or not address.is_private or address.is_loopback:
            raise ValueError('仅允许连接局域网 IPv4 地址')
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,31}', username):
            raise ValueError('无效 SSH 用户名')
        with self.lock:
            if self.connected or self.connecting:
                raise Conflict('已有连接，请先断开')
            self.connecting = True
            self.error = None
            self.host, self.username = host, username
            self.connection_id = uuid.uuid4().hex
            generation = self.connection_id
        self.log('正在连接机器人 ' + host)
        threading.Thread(target=self._connect, args=(host, username, password, generation), daemon=True).start()

    def _connect(self, host, username, password, generation):
        import paramiko
        client = paramiko.SSHClient()
        try:
            client.load_system_host_keys()
            client.load_host_keys(str(ROOT/'robot_known_hosts'))
            client.set_missing_host_key_policy(paramiko.RejectPolicy())
            client.connect(host, username=username, password=password or None, timeout=6,
                           auth_timeout=6, banner_timeout=6, look_for_keys=not bool(password),
                           allow_agent=not bool(password))
            password = None
            client.get_transport().set_keepalive(2)
            policy = base64.b64encode((ROOT/'policy.py').read_bytes()).decode()
            worker = base64.b64encode((ROOT/'robot_worker.py').read_bytes()).decode()
            program = ("import base64,sys,types; p=types.ModuleType('policy'); "
                       "exec(base64.b64decode('"+policy+"'),p.__dict__); sys.modules['policy']=p; "
                       "exec(compile(base64.b64decode('"+worker+"'),'qiyuan_worker','exec'))")
            command = 'source /opt/ros/humble/setup.bash; source /robot/software/app_proxy/setup.bash; exec python3 -u -c ' + shlex.quote(program)
            stdin, stdout, stderr = client.exec_command('bash -lc '+shlex.quote(command), timeout=8)
            # Bounded channel IO also keeps a dropped network from blocking Stop forever.
            stdout.channel.settimeout(15)
            with self.lock:
                if generation != self.connection_id:
                    client.close()
                    return
                self.client, self.stream = client, stdin
            threading.Thread(target=self._stderr, args=(stderr,), daemon=True).start()
            for line in stdout:
                try:
                    event = json.loads(line)
                except (ValueError, TypeError):
                    continue
                self.receive(event)
            raise ConnectionError('机器人连接已关闭')
        except Exception as exc:
            with self.lock:
                if generation == self.connection_id:
                    self.connected = self.connecting = False
                    self.stream = self.client = None
                    self.error = str(exc) or type(exc).__name__
                    if self.job and self.job['status'] in ('running', 'stopping'):
                        self.job = {**self.job, 'status': 'unknown', 'message': '连接中断，动作结果未知；请现场确认'}
                    self.log('连接已中断：'+self.error, 'error')
        finally:
            client.close()

    def _stderr(self, stream):
        try:
            for line in stream:
                if line.strip():
                    self.log(line.strip()[:400], 'warning')
        except Exception:
            pass

    def receive(self, event):
        kind = event.get('event')
        with self.lock:
            if kind == 'ready':
                self.connected, self.connecting = True, False
                self.log('SSH 与 ROS 2 已连接，仅查询状态')
            elif kind == 'state':
                self.state = event['state']
                self.last_state = time.monotonic()
            elif kind == 'telemetry':
                self.telemetry = event
                self.last_telemetry = time.monotonic()
            elif kind == 'progress' and self.job:
                self.job = {**self.job, 'progress': event, 'message': event.get('message', '')}
            elif kind in ('done', 'failed', 'cancelled') and self.job and self.job['id'] == event.get('id'):
                message = event.get('message') or event.get('result', {}).get('message', '完成')
                self.job = {**self.job, 'status': kind, 'message': message, 'result': event.get('result')}
                self.log(message, 'success' if kind == 'done' else 'warning')
                self.owner = None
            elif kind == 'velocity_stopped':
                self.log('已发送零速度并释放转向控制源；累计 %.1f°' % abs(event.get('degrees', 0)))
            elif kind == 'linear_stopped':
                self.log('已发送零速度并释放移动控制源；位移约 %.2f 米' % event.get('distance', 0))
            elif kind in ('warning', 'fatal'):
                self.log(event.get('message', kind), 'warning')

    def heartbeat(self, owner):
        with self.lock:
            if owner == self.owner:
                self.owner_heartbeat = time.monotonic()

    def hold(self, owner, job_id):
        with self.lock:
            if self.job and self.job['id'] == job_id and self.owner == owner and self.job['status'] == 'running' and self.job['command']['action'] in ('move', 'turn'):
                self.send(dict(type='hold', id=job_id))

    def release(self, owner, job_id):
        with self.lock:
            if self.job and self.job['id'] == job_id and self.owner == owner and self.job['status'] == 'running' and self.job['command']['action'] in ('move', 'turn'):
                self.stop()

    def start(self, body):
        command = validate(body)
        owner = body.get('owner')
        if not isinstance(owner, str) or not 8 <= len(owner) <= 80:
            raise ValueError('无效控制会话')
        if body.get('armed') is not True:
            raise ValueError('请先确认现场安全并启用控制')
        with self.lock:
            if not self.connected or time.monotonic()-self.last_state > 3:
                raise Conflict('机器人状态尚未就绪或已过期')
            if self.job and self.job['status'] in ('running', 'stopping'):
                raise Conflict('已有动作执行中，请等待完成或停止')
            if not self.state or self.state['status'] != 100:
                raise Conflict('机器人正在切换姿态')
            from policy import path
            if command['action'] in ('turn', 'move'):
                if self.state['value'] != 300:
                    raise Conflict('移动和转向需要双足站立模式')
            else:
                path(command['action'], self.state['value'])
            self.owner = owner
            self.owner_heartbeat = time.monotonic()
            self.job = dict(id=uuid.uuid4().hex, status='running', command=command, message='准备执行', started=time.time())
            job = self.job.copy()
            try:
                self.send(dict(type='command', id=job['id'], **command))
            except Exception:
                self.job = {**job, 'status': 'unknown', 'message': '发送结果未知，未重试'}
                raise
            self.log('开始执行：'+{'quadruped': '四足站立', 'biped': '双足起立', 'turn': '原地转向', 'move': '前进' if command.get('direction') == 'forward' else '后退'}[command['action']])
            return job

    def stop(self):
        with self.lock:
            if self.stream is None:
                raise Conflict('连接已断开，请使用现场急停')
            self.send(dict(type='stop'))
            if self.job and self.job['status'] == 'running':
                self.job = {**self.job, 'status': 'stopping', 'message': '停止请求已发送'}
            self.log('请求停止移动 / 取消后续步骤；已开始的姿态过渡由机载控制器完成', 'warning')

    def disconnect(self):
        with self.lock:
            if self.job and self.job['status'] in ('running', 'stopping'):
                raise Conflict('请先停止并等待当前任务结束，再断开连接')
            self.connection_id = None
            self.connected = self.connecting = False
            client = self.client
            self.client = self.stream = None
            self.state = self.telemetry = None
        if client:
            client.close()
        self.camera.stop()
        self.log('已断开机器人连接')

    def watchdog(self):
        while not self.shutdown.wait(.3):
            try:
                with self.lock:
                    active = self.job and self.job['status'] in ('running', 'stopping')
                    stale = active and time.monotonic()-self.owner_heartbeat > 1.5
                    stream = self.stream
                if stream:
                    if stale:
                        if self.job['status'] == 'running':
                            self.stop()
                            self.log('控制页面失联，已请求停止', 'warning')
                        # Do not renew the remote watchdog lease without the browser.
                    else:
                        self.send(dict(type='heartbeat'))
            except Exception:
                pass


class Handler(BaseHTTPRequestHandler):
    server_version = 'QiyuanConsole/1.0'

    def log_message(self, *_):
        pass

    def respond(self, code, payload, content_type='application/json; charset=utf-8'):
        raw = json.dumps(payload, ensure_ascii=False).encode() if isinstance(payload, (dict, list)) else payload
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def local_request(self):
        host = self.headers.get('Host', '')
        allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        origin = self.headers.get('Origin')
        return host in allowed and (not origin or origin in {'http://'+h for h in allowed})

    def do_GET(self):
        if not self.local_request():
            return self.respond(403, dict(error='仅限本机访问'))
        if self.path == '/api/bootstrap':
            return self.respond(200, dict(token=self.server.token))
        if self.path == '/api/state':
            return self.respond(200, self.server.console.snapshot())
        if self.path == '/api/camera/frame':
            if not secrets.compare_digest(self.headers.get('X-Console-Token', ''), self.server.token):
                return self.respond(403, dict(error='无效控制会话'))
            if not self.server.console.connected:
                return self.respond(503, dict(error='请先连接机器人'))
            frame, error, sequence = self.server.console.camera.latest()
            if frame is None:
                return self.respond(503, dict(error=error))
            return self.respond(200, frame, 'image/jpeg')
        files = {'/': 'index.html', '/app.js': 'app.js', '/style.css': 'style.css'}
        filename = files.get(self.path)
        if filename is None:
            return self.respond(404, dict(error='未找到'))
        target = ROOT/'static'/filename
        self.respond(200, target.read_bytes(), (mimetypes.guess_type(filename)[0] or 'text/plain')+'; charset=utf-8')

    def do_POST(self):
        if not self.local_request() or not secrets.compare_digest(self.headers.get('X-Console-Token', ''), self.server.token):
            return self.respond(403, dict(error='控制会话无效，请刷新页面'))
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 4096:
                raise ValueError('请求大小无效')
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError('无效请求')
            console = self.server.console
            if self.path == '/api/connect':
                console.connect(body.get('host', '192.168.1.7'), body.get('username', 'run'), body.get('password', ''))
            elif self.path == '/api/disconnect':
                console.disconnect()
            elif self.path == '/api/command':
                return self.respond(202, console.start(body))
            elif self.path == '/api/stop':
                console.stop()
            elif self.path == '/api/heartbeat':
                console.heartbeat(body.get('owner'))
            elif self.path == '/api/hold':
                console.hold(body.get('owner'), body.get('id'))
            elif self.path == '/api/release':
                console.release(body.get('owner'), body.get('id'))
            elif self.path == '/api/camera/start':
                if not console.connected:
                    raise Conflict('请先连接机器人')
                console.camera.start(console.host, body.get('camera', 'head_stereo_left'))
            elif self.path == '/api/camera/stop':
                console.camera.stop()
            else:
                return self.respond(404, dict(error='未找到'))
            self.respond(200, dict(ok=True))
        except Conflict as exc:
            self.respond(409, dict(error=str(exc)))
        except (ValueError, TypeError, KeyError) as exc:
            self.respond(400, dict(error=str(exc)))
        except Exception as exc:
            self.respond(500, dict(error='操作失败：'+str(exc)))


def main():
    parser = argparse.ArgumentParser(description='启元机器人本地控制台')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--password-stdin', action='store_true', help='从 stdin 读取一次密码并自动连接默认机器人；不落盘')
    args = parser.parse_args()
    console = Console()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.console, server.token = console, secrets.token_urlsafe(32)
    if args.password_stdin:
        import getpass
        password = getpass.getpass('Robot SSH password: ') if sys.stdin.isatty() else sys.stdin.readline().rstrip('\n')
        console.connect('192.168.1.7', 'run', password)
        password = None
    print(f'启元控制台：http://127.0.0.1:{args.port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            console.stop()
            time.sleep(2.5)
        except Exception:
            pass
        console.shutdown.set()
        console.camera.close()
        if console.client:
            console.client.close()
        server.server_close()


if __name__ == '__main__':
    main()
