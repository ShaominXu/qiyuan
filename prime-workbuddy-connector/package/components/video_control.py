"""Start one identity-pinned, local-only camera reader; never restart robot services."""
import argparse
import contextlib
import importlib.util
import json
import math
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

from suite_common import HOST, SERIAL, SETTINGS, STATE, ROOT, file_lock, VIDEO_APP_ID, CAMERA, SETTINGS_PATH
from video_broker_state import broker_directory, camera_port
from session_client import startup_lock
STATE = broker_directory()
LEASE_ID = "cli:" + str(SETTINGS_PATH)

APP_ID = VIDEO_APP_ID
PORT = camera_port()
URL = f'http://127.0.0.1:{PORT}'
VIEWER = ROOT / 'components' / 'robot-live-viewer'
SESSION = STATE / 'video-session.json'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(path, token=None):
    global PORT, URL
    PORT = camera_port(); URL = f'http://127.0.0.1:{PORT}'
    headers = {'X-Viewer-Token': token, 'X-Video-Lease': LEASE_ID} if token else {}
    value = urllib.request.Request(URL + path, data=b'' if token else None, headers=headers)
    with OPENER.open(value, timeout=3) as response:
        data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            raise ValueError('本地视频回执过大')
        return data, response.headers


def status():
    try:
        raw, headers = request('/api/status')
    except urllib.error.URLError as error:
        if isinstance(error.reason, ConnectionRefusedError):
            return {'ok': True, 'running': False, 'state': 'stopped', 'online': False,
                    'local_url': URL + '/'}
        raise RuntimeError('本地视频状态未确认，未重复启动：' + str(error)) from error
    data = json.loads(raw)
    if (headers.get_content_type() != 'application/json' or data.get('app_id') != APP_ID
            or data.get('host') != HOST or data.get('serial') != SERIAL
            or data.get('camera') != CAMERA):
        raise RuntimeError('本地视频端口已被其他服务占用或机器人身份不匹配')
    data.update(ok=True, running=True, local_url=URL + '/')
    return data


def owned_session(value):
    try:
        session = json.loads(SESSION.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise RuntimeError('视频由另一应用管理；只共享读取，不停止或恢复它') from error
    if (not value.get('run_id') or value.get('run_id') != session.get('run_id')
            or session.get('host') != HOST or session.get('serial') != SERIAL
            or session.get('app_id') != APP_ID or session.get('port') != PORT
            or not isinstance(session.get('token'), str)):
        raise RuntimeError('视频实例身份不匹配，未更改或停止其他进程')
    return session


def start(resume=True):
    """Acquire this caller's lease on the shared reader; other readers are independent."""
    with startup_lock(STATE):
        current = status()
        if current['running']:
            session = owned_session(current)
            request('/api/start', session['token'])
            return {**status(), 'started': False, 'reused': True}
        missing = [name for name in ('av', 'PIL') if importlib.util.find_spec(name) is None]
        if missing:
            raise RuntimeError('缺少视频依赖，请重新运行安装入口：' + ', '.join(missing))
        # The reader validates its upstream connection; a parent-process query
        # cannot establish the identity of the child's later transport.
        STATE.mkdir(parents=True, exist_ok=True)
        run_id = secrets.token_hex(24)
        command = [sys.executable, '-X', 'utf8', '-u', str(VIEWER / 'server.py'),
                   '--run-id', run_id, '--port', str(PORT), '--lease-id', LEASE_ID]
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
        with (STATE / 'video.log').open('ab') as log:
            child = subprocess.Popen(command, cwd=VIEWER, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=log, **options)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            current = status()
            if current['running']:
                if current.get('run_id') != run_id:
                    raise RuntimeError('另一个视频实例先占用端口，请检查状态')
                return {**current, 'started': True, 'reused': False}
            if child.poll() is not None:
                raise RuntimeError('视频服务启动失败，请查看本机 video.log')
            time.sleep(.15)
        raise RuntimeError('视频启动回执尚未确认，请检查 status，不要重复启动')


def stop():
    with startup_lock(STATE):
        value = status()
        if not value['running']:
            return {**value, 'already_stopped': True}
        session = owned_session(value)
        request('/api/stop', session['token'])
        return {**status(), 'subscription_released': True,
                'message': '已释放本次 CLI 视频订阅；其他读者继续观看'}


def open_preview():
    value = start()
    opened = webbrowser.open(URL + '/')
    return {**value, 'browser_opened': bool(opened)}


def snapshot(output=None):
    value = status()
    age = value.get('frame_age_seconds')
    if (not value.get('online') or not isinstance(age, (int, float))
            or not math.isfinite(age) or not 0 <= age < 3):
        raise RuntimeError('没有实时视频画面，未保存旧帧')
    raw, headers = request('/frame.jpg')
    frame_age = float(headers.get('X-Frame-Age', 'nan'))
    if (headers.get_content_type() != 'image/jpeg' or not raw.startswith(b'\xff\xd8')
            or not raw.endswith(b'\xff\xd9') or not 0 <= frame_age < 3):
        raise RuntimeError('快照不是新鲜的 JPEG 画面')
    if output:
        target = Path(output)
        if not target.is_absolute() or target.suffix.lower() not in ('.jpg', '.jpeg'):
            raise ValueError('快照路径必须是绝对 JPG 文件路径')
    else:
        target = STATE / 'snapshots' / (time.strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(3) + '.jpg')
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as destination:
        destination.write(raw)
    return {'ok': True, 'output': str(target), 'bytes': len(raw), 'images_saved': 1,
            'host': HOST, 'serial': SERIAL}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'status', 'stop', 'open', 'snapshot'])
    parser.add_argument('--output')
    options = parser.parse_args()
    if options.output and options.action != 'snapshot':
        parser.error('--output 仅用于 snapshot')
    try:
        value = {'start': start, 'status': status, 'stop': stop, 'open': open_preview,
                 'snapshot': lambda: snapshot(options.output)}[options.action]()
        print(json.dumps(value, ensure_ascii=False))
    except Exception as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
