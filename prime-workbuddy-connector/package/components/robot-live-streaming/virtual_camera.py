"""Portable OBS Virtual Camera output, with authenticated local ownership."""
import argparse
import io
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from suite_common import HOST, SERIAL, ROOT, STATE, atomic_json, file_lock, MODEL_ID
import video_control

APP_ID = f'qiyuan-{MODEL_ID}-virtual-camera'
SESSION = STATE / 'virtual-camera-session.json'
LAST = STATE / 'virtual-camera-last-status.json'
WIDTH, HEIGHT, FPS = 640, 480, 30
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
OBS_HELP = ('请安装官方 OBS 和虚拟摄像头组件。macOS 13 及以上使用 OBS 30+，'
            '先在 OBS 启动再停止一次虚拟摄像头并批准系统提示，随后关闭 OBS 的虚拟摄像头输出。'
            '本工具不安装驱动，不停止其他应用。')


def _request(session, stop=False):
    port = session.get('port')
    if (session.get('app_id') != APP_ID or session.get('host') != HOST
            or session.get('serial') != SERIAL or session.get('suite_root') != str(ROOT)
            or not isinstance(port, int) or not 1 <= port <= 65535
            or not isinstance(session.get('token'), str)):
        raise RuntimeError('虚拟摄像头会话身份不匹配，未操作其他程序')
    headers = {'X-Virtual-Camera-Token': session['token']} if stop else {}
    request = urllib.request.Request(f'http://127.0.0.1:{port}/' + ('stop' if stop else 'status'),
                                     data=b'' if stop else None, headers=headers)
    with OPENER.open(request, timeout=4) as response:
        raw = response.read(16385)
        if len(raw) > 16384 or response.headers.get_content_type() != 'application/json':
            raise RuntimeError('虚拟摄像头控制回执异常')
        value = json.loads(raw)
    if (value.get('app_id') != APP_ID or value.get('run_id') != session.get('run_id')
            or value.get('host') != HOST or value.get('serial') != SERIAL
            or value.get('suite_root') != str(ROOT)):
        raise RuntimeError('虚拟摄像头端口属于其他实例，未操作其他程序')
    return value


def last_status():
    try:
        value = json.loads(LAST.read_text(encoding='utf-8'))
        if (value.get('app_id') == APP_ID and value.get('host') == HOST
                and value.get('serial') == SERIAL and value.get('suite_root') == str(ROOT)):
            return {**value, 'running': False}
    except (OSError, ValueError):
        pass
    return {'ok': True, 'app_id': APP_ID, 'running': False, 'state': 'stopped'}


def status():
    try:
        session = json.loads(SESSION.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return last_status()
    try:
        return {**_request(session), 'running': True}
    except urllib.error.URLError as error:
        if isinstance(error.reason, ConnectionRefusedError):
            return last_status()
        raise RuntimeError('虚拟摄像头状态未确认，未重复启动') from error


def start():
    with file_lock('suite-virtual-camera-control'):
        current = status()
        if current.get('running'):
            return {**current, 'already_running': True}
        # A shared preview's manual pause remains in force.
        video = video_control.start(resume=False)
        STATE.mkdir(exist_ok=True, parents=True)
        run_id = secrets.token_hex(24)
        command = [sys.executable, '-X', 'utf8', '-u', str(Path(__file__).resolve()),
                   'run', '--run-id', run_id]
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
        with (STATE / 'virtual-camera.log').open('ab') as log:
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     cwd=ROOT, **options)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            current = status()
            if current.get('run_id') == run_id:
                if current.get('state') in ('streaming', 'reconnecting', 'needs_component', 'error'):
                    return {**current, 'video': video}
            if child.poll() is not None:
                current = last_status()
                if current.get('run_id') == run_id:
                    return current
                raise RuntimeError('虚拟摄像头启动失败，请查看本机 virtual-camera.log')
            time.sleep(.2)
        raise RuntimeError('虚拟摄像头启动回执尚未确认，请检查 status')


def stop():
    with file_lock('suite-virtual-camera-control'):
        current = status()
        if not current.get('running'):
            return {'ok': True, 'state': 'stopped', 'already_stopped': True}
        session = json.loads(SESSION.read_text(encoding='utf-8'))
        if session.get('run_id') != current.get('run_id'):
            raise RuntimeError('实例已变化，未停止其他进程')
        _request(session, stop=True)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            # The HTTP listener may already be closing. The worker publishes
            # this receipt only after its own virtual-camera context is closed.
            current = last_status()
            if current.get('run_id') == session['run_id'] and not current.get('running'):
                return {'ok': True, 'state': 'stopped', 'shared_video_preserved': True}
            time.sleep(.15)
        raise RuntimeError('已请求停止，尚未确认退出；未按 PID 强制结束')


class LatestFrame:
    """One background consumer; rendering never blocks on a network read."""
    def __init__(self, stop_event):
        self.stop = stop_event
        self.lock = threading.Lock()
        self.frame = None
        self.received_at = 0
        self.sequence = -1
        self.count = 0
        self.error = ''
        self.fatal = False
        self.source_fps = 0

    def work(self):
        import numpy as np
        from PIL import Image, ImageOps
        while not self.stop.is_set():
            began = time.monotonic()
            try:
                source = video_control.status()
                if not source.get('running') or source.get('state') == 'stopped':
                    raise RuntimeError('视频已暂停或本地视频服务尚未启动')
                if source.get('state') == 'error':
                    raise RuntimeError(source.get('error', '视频源错误'))
                raw, headers = video_control.request('/frame.jpg')
                age = float(headers.get('X-Frame-Age', 'nan'))
                sequence = int(headers.get('X-Frame-Sequence', '-1'))
                if (headers.get_content_type() != 'image/jpeg' or not 0 <= age < 3
                        or sequence < 0 or not raw.startswith(b'\xff\xd8')):
                    raise RuntimeError('视频画面已过期或格式错误')
                if sequence != self.sequence:
                    with Image.open(io.BytesIO(raw)) as image:
                        image = ImageOps.pad(image.convert('RGB'), (WIDTH, HEIGHT), color='black')
                        frame = np.ascontiguousarray(image, dtype=np.uint8)
                    with self.lock:
                        self.frame = frame
                        self.received_at = time.monotonic() - age
                        self.sequence = sequence
                        self.count += 1
                        self.error = ''
                        self.source_fps = source.get('fps', 0)
            except Exception as error:
                with self.lock:
                    self.error = str(error)
                    # Identity/foreign port errors never consume its frames.
                    if '身份不匹配' in str(error) or '其他服务' in str(error):
                        self.frame = None
                        self.fatal = True
                if self.fatal:
                    return
            self.stop.wait(max(.01, .05 - (time.monotonic() - began)))

    def snapshot(self):
        with self.lock:
            age = time.monotonic() - self.received_at if self.received_at else None
            fresh = self.frame is not None and age is not None and 0 <= age < 3
            return self.frame if fresh else None, self.count, age, self.error, self.fatal, self.source_fps


def run(run_id):
    stop_event = threading.Event()
    token = secrets.token_hex(24)
    lock = threading.Lock()
    state = {'ok': True, 'app_id': APP_ID, 'run_id': run_id, 'host': HOST, 'serial': SERIAL,
             'suite_root': str(ROOT), 'state': 'loading', 'running': True,
             'width': WIDTH, 'height': HEIGHT, 'output_fps': FPS,
             'audio': False, 'frames_sent': 0, 'source_frames': 0}

    def snapshot():
        with lock:
            result = dict(state)
        updated = result.get('updated_at')
        if isinstance(updated, (int, float)):
            elapsed = max(0, time.time() - updated)
            result['heartbeat_age_seconds'] = round(elapsed, 3)
            age = result.get('frame_age_seconds')
            if isinstance(age, (int, float)):
                result['frame_age_seconds'] = round(age + elapsed, 3)
            if elapsed >= 3 and result.get('running'):
                result.update(online=False, state='output_stalled',
                              error='虚拟摄像头输出循环没有更新，请检查设备占用或系统休眠')
        return result

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, code, value):
            raw = json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def local(self):
            return self.headers.get('Host') in {f'127.0.0.1:{self.server.server_port}',
                                                f'localhost:{self.server.server_port}'}

        def do_GET(self):
            if not self.local():
                return self.respond(403, {'error': 'Local access only'})
            if self.path != '/status':
                return self.respond(404, {'error': 'Unknown endpoint'})
            return self.respond(200, snapshot())

        def do_POST(self):
            if (not self.local() or self.path != '/stop'
                    or not secrets.compare_digest(self.headers.get('X-Virtual-Camera-Token', ''), token)):
                return self.respond(403, {'error': 'Local token required'})
            stop_event.set()
            self.respond(200, snapshot())

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    atomic_json(SESSION, {'app_id': APP_ID, 'run_id': run_id, 'host': HOST, 'serial': SERIAL,
                          'suite_root': str(ROOT), 'port': server.server_port,
                          'token': token, 'pid': os.getpid()})
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    source = LatestFrame(stop_event)
    source_thread = None
    initialized = False
    try:
        import numpy as np
        import pyvirtualcam
        from PIL import Image, ImageDraw
        if sys.platform not in ('win32', 'darwin'):
            raise RuntimeError('当前安装包仅提供 Windows 和 macOS 的 OBS 后端')
        placeholder = Image.new('RGB', (WIDTH, HEIGHT), '#101821')
        draw = ImageDraw.Draw(placeholder)
        draw.text((30, HEIGHT // 2 - 10), 'Robot camera reconnecting...', fill='white')
        offline = np.ascontiguousarray(placeholder, dtype=np.uint8)
        with pyvirtualcam.Camera(width=WIDTH, height=HEIGHT, fps=FPS, fmt=pyvirtualcam.PixelFormat.RGB,
                                 backend='obs', print_fps=False) as camera:
            initialized = True
            with lock:
                state.update(state='reconnecting', device=camera.device)
            source_thread = threading.Thread(target=source.work, daemon=True)
            source_thread.start()
            while not stop_event.is_set():
                frame, count, age, error, fatal, source_fps = source.snapshot()
                if fatal:
                    raise RuntimeError(error)
                camera.send(frame if frame is not None else offline)
                with lock:
                    state.update(state='streaming' if frame is not None else 'reconnecting',
                                 online=frame is not None, frames_sent=state['frames_sent'] + 1,
                                 source_frames=count, source_fps=source_fps,
                                 frame_age_seconds=round(age, 3) if age is not None else None,
                                 error=error, updated_at=time.time())
                camera.sleep_until_next_frame()
    except Exception as error:
        with lock:
            state.update(ok=False, state='error' if initialized else 'needs_component',
                         error=str(error), message='' if initialized else OBS_HELP)
    finally:
        stop_event.set()
        if source_thread:
            source_thread.join(timeout=4)
        server.shutdown()
        server.server_close()
        with lock:
            state['running'] = False
            if state['ok']:
                state['state'] = 'stopped'
        atomic_json(LAST, snapshot())
        try:
            if json.loads(SESSION.read_text(encoding='utf-8')).get('run_id') == run_id:
                SESSION.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'status', 'stop', 'run'])
    parser.add_argument('--run-id')
    options = parser.parse_args()
    if options.action == 'run':
        if not options.run_id:
            parser.error('run requires --run-id')
        run(options.run_id)
        return 0
    try:
        value = {'start': start, 'status': status, 'stop': stop}[options.action]()
        print(json.dumps(value, ensure_ascii=False))
        return 0 if value.get('ok', True) else 1
    except Exception as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
