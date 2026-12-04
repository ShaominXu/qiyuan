"""WorkBuddy local-file audio player. PCM crosses LAN; music stays on this PC."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
# PyAV supplies platform-specific FFmpeg decoding through the target-machine environment.
import av

import argparse
import array
import base64
import ctypes
import hmac
import http.client
import json
import math
import os
import secrets
import shlex
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from suite_common import HOST, RPC_PORT, SETTINGS, SERIAL, FIRMWARE, MODEL_ID, STATE as SUITE_STATE, rpc, identity, atomic_json as shared_atomic_json
import credentials
from paramiko import ChannelException
BRIDGE_PORT, LOCAL_PORT, RATE, BLOCK = 6001, int(SETTINGS.get('audio_local_port',8772)), 24000, 960
APP_ID = f'workbuddy-{MODEL_ID}-pc-audio'
# Tokens remain local to this installed suite and are not distributed.
STATE = SUITE_STATE / 'audio'
CONFIG, JOB, LAST = STATE / 'connection.json', STATE / 'active.json', STATE / 'last-result.json'
EXTENSIONS = {'.wav', '.mp3', '.flac', '.m4a', '.aac', '.ogg', '.opus', '.wma', '.mp4'}


def atomic_json(path, value):
    shared_atomic_json(path, value)


def load_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None


def receive(sock, count):
    out = bytearray()
    while len(out) < count:
        part = sock.recv(count - len(out))
        if not part:
            raise EOFError('音频连接中断。')
        out.extend(part)
    return bytes(out)


def send_json(sock, value):
    raw = json.dumps(value).encode('utf-8')
    sock.sendall(struct.pack('!I', len(raw)) + raw)


def receive_json(sock):
    length = struct.unpack('!I', receive(sock, 4))[0]
    if length > 16384:
        raise RuntimeError('音频桥回执过大。')
    result = json.loads(receive(sock, length))
    if result.get('app_id') not in (None, f'workbuddy-{MODEL_ID}-audio-bridge'):
        raise RuntimeError('音频桥身份不匹配。')
    if result.get('ok') is not True:
        raise RuntimeError(result.get('error') or '音频桥拒绝请求。')
    return result


def bridge_command(config, command):
    with __import__("ssh_transport").tcp_connection(BRIDGE_PORT, timeout=8) as sock:
        sock.settimeout(3)
        send_json(sock, {'token': config['token'], 'command': command})
        result = receive_json(sock)
        if command == 'status' and result.get('serial') != SERIAL:
            raise RuntimeError('音频桥序列号不匹配。')
        return result


def _setup_locked(password=None, checked=None):
    checked = identity() if checked is None else checked
    if password is not None:
        credentials.setup(password=password, interactive=False)
    config = load_json(CONFIG)
    status = None
    if config and config.get('serial') != SERIAL:
        raise RuntimeError('已保存音频桥不属于当前机器人。')
    if config:
        config = {**config, 'host': HOST}
        try:
            status = bridge_command(config, 'status')
        except (OSError, EOFError, RuntimeError, ChannelException):
            status = None
        if status:
            if status.get('version') == 3:
                atomic_json(CONFIG, config)
                return {'ok': True, 'reused': True, **checked, 'bridge': status}
            if status.get('playing'):
                raise RuntimeError('旧音频桥正在播放，请先停止本技能音乐。')
            bridge_command(config, 'shutdown'); time.sleep(.3)
            status = None
    if status is None and config:
        # Migrate v2's LAN-bound bridge only after authenticating its saved token/SN.
        # Never send a shutdown to an unknown listener or interrupt active playback.
        ssh = __import__('ssh_transport').connect()
        try:
            legacy = ssh.get_transport().open_channel('direct-tcpip', (HOST, BRIDGE_PORT), ('127.0.0.1', 0), timeout=5)
        except (OSError, ChannelException):
            legacy = None
        if legacy is not None:
            with legacy:
                legacy.settimeout(3)
                send_json(legacy, {'token': config['token'], 'command': 'status'})
                previous = receive_json(legacy)
            if previous.get('serial') != SERIAL or previous.get('version') != 2:
                raise RuntimeError('旧音频桥身份或版本不符，未迁移。')
            if previous.get('playing'):
                raise RuntimeError('旧音频桥正在播放，未迁移；请先停止本套件音频。')
            with ssh.get_transport().open_channel('direct-tcpip', (HOST, BRIDGE_PORT), ('127.0.0.1', 0), timeout=5) as legacy:
                legacy.settimeout(3)
                send_json(legacy, {'token': config['token'], 'command': 'shutdown'})
                receive_json(legacy)
            time.sleep(.3)
    if status is None:
        try:
            occupied = __import__('ssh_transport').connect().get_transport().open_channel('direct-tcpip', ('127.0.0.1', BRIDGE_PORT), ('127.0.0.1', 0), timeout=8)
        except (OSError, __import__('paramiko').ChannelException):
            occupied = None
        if occupied is not None:
            occupied.close()
            raise RuntimeError('机器人 6001 端口已有服务，当前凭据不能确认所有权；未替换或重复创建。')
    with credentials.connection() as ssh:
        _, out, err = ssh.exec_command("command -v aplay; grep -A 3 'pcm.multiplay_def' /etc/asound.conf", timeout=8, get_pty=True)
        check = out.read(8192).decode('utf-8', errors='replace')
        if '/usr/bin/aplay' not in check or 'pcm.multiplay_def' not in check:
            raise RuntimeError('未找到已核对的共享扬声器输出，未改写音频配置。')
        token = secrets.token_hex(32)
        session = {'model': MODEL_ID, 'host': '127.0.0.1', 'serial': SERIAL, 'port': BRIDGE_PORT, 'token': token}
        config = {'host': HOST, 'serial': SERIAL, 'token': token}
        atomic_json(CONFIG, config)
        source = (ROOT / 'robot_bridge.py').read_text(encoding='utf-8')
        launcher = "import os,json\n" + 'cfg=' + repr(session) + '\nsource=' + repr(source) + '\n'
        launcher += "pid=os.fork()\nif pid:\n print(json.dumps({'spawned_pid':pid}),flush=True)\nelse:\n os.setsid()\n fd=os.open('/dev/null',os.O_RDWR)\n for i in (0,1,2): os.dup2(fd,i)\n if fd>2: os.close(fd)\n exec(compile(source,'<workbuddy-audio-bridge>','exec'),{'__name__':'__main__','SESSION_CONFIG':cfg})\n"
        inp, out, err = ssh.exec_command('/usr/bin/python3 -u -', timeout=8)
        inp.write(launcher); inp.channel.shutdown_write()
        out.read(2048)
        if out.channel.recv_exit_status() != 0:
            raise RuntimeError('临时音频桥启动回执未确认，不重复创建。')
        deadline = time.monotonic() + 5
        while True:
            try:
                status = bridge_command(config, 'status'); break
            except (OSError, EOFError, ChannelException) as error:
                if time.monotonic() >= deadline:
                    raise RuntimeError('临时桥启动结果未知，不重复创建，请先检查连接。') from error
                time.sleep(.1)
        atomic_json(CONFIG, config)
        return {'ok': True, 'reused': False, **checked, 'bridge': status,
                'robot_files_uploaded': 0, 'robot_configuration_modified': False,
                'audio_capture_opened': False}


def setup(password=None, checked=None):
    with credentials.file_lock('audio-setup'):
        return _setup_locked(password, checked)


def av_module():
    return av


def file_info(path):
    path = Path(path).expanduser()
    if not path.is_absolute() or str(path).startswith(('\\\\', '//')) or not path.is_file() or path.suffix.lower() not in EXTENSIONS:
        raise ValueError('请指定电脑上已有音频文件的绝对路径；支持 MP3、WAV、FLAC、M4A、AAC、OGG 等。')
    path = path.resolve()
    av = av_module()
    with av.open(str(path), options={'protocol_whitelist': 'file,pipe'}) as container:
        if not container.streams.audio:
            raise ValueError('文件没有可解码的音频轨。')
        stream = container.streams.audio[0]
        duration = float(stream.duration * stream.time_base) if stream.duration is not None else float(container.duration or 0) / av.time_base
        return {'file': str(path), 'duration_seconds': duration, 'codec': stream.codec_context.name,
                'source_sample_rate': stream.codec_context.sample_rate, 'size_bytes': path.stat().st_size}


def pcm_blocks(path, gain=0.3, seconds=None):
    av = av_module()
    if not math.isfinite(gain) or not 0.01 <= gain <= 1:
        raise ValueError('gain 须为 0.01～1，默认 0.3。')
    if seconds is not None and (not math.isfinite(seconds) or not 0.2 <= seconds <= 3600):
        raise ValueError('截取时长须为 0.2～3600 秒。')
    cap = round(seconds * RATE) * 2 if seconds is not None else None
    sent, pending = 0, bytearray()
    def converted(frames):
        nonlocal sent, pending
        for frame in frames:
            data = bytes(frame.planes[0])[:frame.samples * 2]
            samples = array.array('h')
            samples.frombytes(data)
            if sys.byteorder != 'little':
                samples.byteswap()
            for i, sample in enumerate(samples):
                samples[i] = max(-32768, min(32767, round(sample * gain)))
            if sys.byteorder != 'little':
                samples.byteswap()
            pending.extend(samples.tobytes())
            while len(pending) >= BLOCK:
                size = BLOCK if cap is None else min(BLOCK, cap - sent)
                if size <= 0:
                    return
                yield bytes(pending[:size])
                del pending[:size]
                sent += size
    with av.open(str(path), options={'protocol_whitelist': 'file,pipe'}) as container:
        resampler = av.AudioResampler(format='s16', layout='mono', rate=RATE)
        for frame in container.decode(audio=0):
            yield from converted(resampler.resample(frame))
            if cap is not None and sent >= cap:
                return
        yield from converted(resampler.resample(None))
        size = len(pending) if cap is None else min(len(pending), max(0, cap - sent))
        if size:
            yield bytes(pending[:size])


def audio_state():
    result = {'volume': rpc('GetVolume').get('audio_volume'), 'is_mute': rpc('GetMute').get('is_mute')}
    if not isinstance(result['is_mute'], bool) or type(result['volume']) is not int or not 0 <= result['volume'] <= 100:
        raise RuntimeError('静音或音量查询无法确认，未发送音频。')
    return result


def check(path=None):
    result = {'ok': True, 'mode': 'check', **identity(), **audio_state(), 'audio_bytes_sent': 0,
              'robot_files_uploaded': 0, 'bridge_setup_attempted': False}
    config = load_json(CONFIG)
    result['local_state_dir'] = str(STATE)
    result['credentials'] = credentials.status()
    result['saved_connection_available'] = bool(config and config.get('token'))
    result['needs_auth'] = result['credentials'].get('needs_auth', True)
    try:
        result['bridge'] = bridge_command(config, 'status') if config and config.get('host') == HOST else {'ready': False, 'reason': 'not configured for current IP'}
    except (OSError, EOFError, RuntimeError, ChannelException) as error:
        result['bridge'] = {'ready': False, 'reason': str(error)}
    result['bridge_ready'] = result.get('bridge', {}).get('version') == 3
    result['ready'] = result['bridge_ready'] and not result['is_mute'] and result['volume'] > 0
    result['audio_capture_opened'] = False
    if path:
        result['audio'] = file_info(path)
    return result


def local_request(meta, command):
    client = http.client.HTTPConnection('127.0.0.1', LOCAL_PORT, timeout=3)
    try:
        client.request('POST' if command == 'stop' else 'GET', '/' + command,
                       body=b'' if command == 'stop' else None, headers={'X-Audio-Token': meta['token']})
        response = client.getresponse()
        result = json.loads(response.read(16384))
        if response.status != 200 or result.get('app_id') != APP_ID:
            raise RuntimeError('本机音频任务接口异常。')
        return result
    finally:
        client.close()


def status():
    meta = load_json(JOB)
    if meta:
        try:
            return local_request(meta, 'status')
        except (OSError, RuntimeError, ChannelException):
            return {'ok': False, 'app_id': APP_ID, 'state': 'unknown', 'worker_pid': meta.get('pid'),
                    'worker_alive': process_running(meta.get('pid')),
                    'error': '本机任务未响应，不能据此断定已停止。'}
    return load_json(LAST) or {'ok': True, 'app_id': APP_ID, 'state': 'idle'}


def process_running(pid):
    if type(pid) is not int or pid <= 0:
        return None
    if os.name != 'nt':
        try:
            os.kill(pid, 0); return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return None
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return False if ctypes.get_last_error() == 87 else None
    try:
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
            return None
        return code.value == 259
    finally:
        kernel.CloseHandle(handle)


def recover_stale_job(meta):
    # Reconcile a killed worker only after both its process and our remote player
    # are confirmed idle. Never stop an active stream to clear a local record.
    if not meta or meta.get('app_id') != APP_ID or not meta.get('token'):
        return False
    if process_running(meta.get('pid')) is not False:
        return False
    config = load_json(CONFIG)
    if not config:
        return False
    try:
        remote = bridge_command(config, 'status')
    except (OSError, EOFError, RuntimeError, ChannelException):
        return False
    if remote.get('playing') is not False:
        return False
    latest = load_json(JOB)
    if not latest:
        return True
    if latest.get('token') != meta['token'] or latest.get('pid') != meta.get('pid'):
        return False
    atomic_json(LAST, {'ok': False, 'app_id': APP_ID, 'host': HOST, 'serial': SERIAL,
                      'state': 'failed', 'previous_worker_exited': True,
                      'error': '上次播放进程已退出，未确认歌曲播放完成；已清理过期任务记录。',
                      'automatic_retry': False})
    JOB.unlink(missing_ok=True)
    return True


def stop():
    meta, config = load_json(JOB), load_json(CONFIG)
    try:
        local = local_request(meta, 'stop') if meta else {'stop_requested': False}
    except (OSError, RuntimeError, ChannelException) as error:
        local = {'stop_requested': False, 'error': str(error)}
    remote = bridge_command(config, 'stop') if config else {'stop_requested': False}
    if meta and recover_stale_job(meta):
        return {'ok': True, 'stop_requested': bool(remote.get('stop_requested')),
                'stale_job_recovered': True, 'status': status(), 'bridge': remote}
    end = time.monotonic() + 6
    while meta and time.monotonic() < end:
        current = status()
        if current.get('state') in ('finished', 'failed', 'idle'):
            return {'ok': current.get('state') != 'failed', 'stop_requested': True, 'status': current, 'bridge': remote}
        time.sleep(0.1)
    return {'ok': True, 'stop_requested': bool(local.get('stop_requested') or remote.get('stop_requested')),
            'bridge': remote, 'status': status(), 'message': '仅停止本技能音乐流；未停止机器人其他音频或动作。'}


def stream_audio(path, gain, seconds, event, progress, config=None):
    config = config if config is not None else load_json(CONFIG)
    if not config or not config.get('token'):
        raise RuntimeError('播放进程缺少已核对的音频桥连接，未发送音频。')
    sent = 0
    with __import__("ssh_transport").tcp_connection(BRIDGE_PORT, timeout=8) as sock:
        sock.settimeout(4)
        send_json(sock, {'token': config['token'], 'command': 'play', 'rate': RATE, 'channels': 1, 'format': 's16le'})
        receive_json(sock)
        progress.update(state='playing')
        started = time.monotonic()
        for block in pcm_blocks(path, gain, seconds):
            if event.is_set():
                break
            sock.sendall(struct.pack('!I', len(block)) + block)
            sent += len(block)
            progress.update(audio_bytes_sent=sent, position_seconds=sent / (RATE * 2))
            # Pace PCM: at most one 20ms block ahead, keeping stop latency small.
            event.wait(max(0, started + sent / (RATE * 2) - time.monotonic()))
        if event.is_set():
            bridge_command(config, 'stop')
            return {'completed': False, 'interrupted': True, 'audio_bytes_sent': sent, 'audibility_verified': False}
        sock.sendall(struct.pack('!I', 0))
        remote = receive_json(sock)
        return {**remote, 'audio_bytes_sent': sent, 'position_seconds': sent / (RATE * 2)}


def worker(request_file, grace_seconds=2):
    request = load_json(Path(request_file))
    Path(request_file).unlink(missing_ok=True)
    event = threading.Event()
    current = {'ok': True, 'app_id': APP_ID, 'host': HOST, 'serial': SERIAL, 'state': 'preparing',
               'file': request['file'], 'gain': request['gain'], 'position_seconds': 0, 'audio_bytes_sent': 0}
    class LocalHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def answer(self, code, value):
            body = json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def authenticated(self):
            return self.headers.get('Host') == f'127.0.0.1:{LOCAL_PORT}' and hmac.compare_digest(self.headers.get('X-Audio-Token', ''), request['token'])
        def do_GET(self):
            if not self.authenticated():
                return self.answer(403, {'error': 'unauthorized'})
            self.answer(200 if self.path == '/status' else 404, current)
        def do_POST(self):
            if not self.authenticated():
                return self.answer(403, {'error': 'unauthorized'})
            if self.path != '/stop' or self.headers.get('Content-Length') != '0' or self.headers.get('Transfer-Encoding'):
                return self.answer(400, {'error': 'invalid stop request'})
            event.set()
            self.answer(200, {'ok': True, 'app_id': APP_ID, 'stop_requested': True})
    server = ThreadingHTTPServer(('127.0.0.1', LOCAL_PORT), LocalHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    atomic_json(JOB, {'app_id': APP_ID, 'pid': os.getpid(), 'token': request['token']})
    try:
        # The file and speaker state can change while a background child starts.
        # Authentication and bridge ownership are checked by the transport and
        # stream handshake using the parent's explicit connection snapshot.
        file_info(request['file'])
        readiness = audio_state()
        if readiness['is_mute'] or not readiness['volume']:
            raise RuntimeError('机器人静音或音量为零；未自行改变音量。')
        if event.is_set():
            result = {'completed': False, 'interrupted': True, 'audio_bytes_sent': 0}
        else:
            # Setup ran in the calling process. Use its explicit connection
            # snapshot instead of re-reading credentials in a background child.
            result = stream_audio(request['file'], request['gain'], request.get('seconds'), event, current,
                                  request['connection'])
        current.update(result=result, state='finished', ok=True)
    except Exception as error:
        current.update(state='failed', ok=False, error=str(error), automatic_retry=False)
    finally:
        atomic_json(LAST, current)
        if grace_seconds:
            time.sleep(grace_seconds)
        server.shutdown()
        server.server_close()
        meta = load_json(JOB)
        if meta and meta.get('token') == request['token']:
            JOB.unlink(missing_ok=True)
    return current


def _play_locked(path, gain=0.3, seconds=None, background=False):
    audio = file_info(path)
    if not math.isfinite(gain) or not 0.01 <= gain <= 1:
        raise ValueError('gain 须为 0.01～1。')
    if seconds is not None and (not math.isfinite(seconds) or not 0.2 <= seconds <= 3600):
        raise ValueError('截取时长须为 0.2～3600 秒。')
    meta = load_json(JOB)
    if meta and recover_stale_job(meta):
        meta = None
    if meta:
        existing = status()
        if existing.get('state') not in ('finished', 'failed'):
            raise RuntimeError('另一个本技能播放任务仍在运行或未响应；先查询或停止，不并发播放。')
        raise RuntimeError('上次任务正在收尾，请稍后重新发起播放。')
    checked = identity()
    readiness = audio_state()
    if readiness['is_mute'] or not readiness['volume']:
        raise RuntimeError('机器人静音或音量为零；未自行改变音量。')
    setup(checked=checked)
    saved = load_json(CONFIG)
    if not saved or saved.get('host') != HOST or saved.get('serial') != SERIAL or not saved.get('token'):
        raise RuntimeError('初始化后未读到当前机器人的完整连接信息，未启动播放。')
    connection = {key: saved[key] for key in ('host', 'serial', 'token')}
    STATE.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(32)
    file = STATE / ('request-' + secrets.token_hex(6) + '.json')
    atomic_json(file, {'file': audio['file'], 'gain': gain, 'seconds': seconds, 'token': token,
                       'connection': connection})
    if not background:
        # Keep the actual player in WorkBuddy's managed command process.
        # Its Windows Job Object kills detached children when that command ends.
        result = worker(file, grace_seconds=0)
        if result.get('state') == 'failed':
            raise RuntimeError(result.get('error') or '播放失败。')
        return {'ok': True, 'started': True, 'mode': 'foreground',
                'completed': result.get('result', {}).get('completed', False),
                'audio': audio, 'status': result,
                'message': '本次播放命令已结束；是否完整播放以 completed 为准，现场声音由用户核对。'}
    with (STATE / 'worker.log').open('ab') as log:
        subprocess.Popen([sys.executable, '-X', 'utf8', str(Path(__file__).resolve()), '_worker', '--request', str(file)],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    end = time.monotonic() + 18
    while time.monotonic() < end:
        meta = load_json(JOB)
        if meta and meta.get('token') == token:
            result = status()
            if result.get('state') in ('playing', 'finished'):
                return {'ok': True, 'started': True, 'mode': 'background', 'audio': audio, 'status': result,
                        'message': '播放任务已启动；完成和停止以 status 回执为准，不代表已现场听到。'}
            if result.get('state') == 'failed':
                raise RuntimeError(result.get('error'))
        time.sleep(0.1)
    raise RuntimeError('本机播放任务启动未确认，请查询 status；不自动重复播放。')


def play(path, gain=0.3, seconds=None, background=False):
    with credentials.file_lock('audio-play'):
        return _play_locked(path, gain, seconds, background)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['setup', 'check', 'play', 'status', 'stop', 'shutdown', '_worker'])
    parser.add_argument('--file')
    parser.add_argument('--gain', type=float, default=0.3)
    parser.add_argument('--seconds', type=float)
    parser.add_argument('--password-stdin', action='store_true')
    parser.add_argument('--request')
    parser.add_argument('--background', action='store_true', help='启动本机后台任务，使用 status 与 stop 查询或停止。')
    args = parser.parse_args()
    if args.password_stdin and args.action != 'setup' or args.request and args.action != '_worker':
        parser.error('参数与操作不匹配。')
    if args.action not in ('play', 'check') and (args.file or args.seconds is not None):
        parser.error('文件参数仅用于 play 或 check。')
    if args.action != 'play' and (args.gain != 0.3 or args.seconds is not None):
        parser.error('gain/seconds 只用于 play。')
    if args.background and args.action != 'play':
        parser.error('background 只用于 play。')
    if args.action == 'play' and not args.file:
        parser.error('play 需要 --file 绝对路径。')
    if args.action == 'setup':
        result = setup(sys.stdin.readline().rstrip('\r\n') if args.password_stdin else None)
    elif args.action == 'check':
        result = check(args.file)
    elif args.action == 'play':
        result = play(args.file, args.gain, args.seconds, background=args.background)
    elif args.action == 'status':
        result = status()
    elif args.action == 'stop':
        result = stop()
    elif args.action == 'shutdown':
        config = load_json(CONFIG)
        result = bridge_command(config, 'shutdown') if config else {'ok': True, 'shutdown_requested': False}
    else:
        if not args.request:
            parser.error('_worker 缺少本机请求文件。')
        worker(args.request)
        return
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'ok': False, 'error': str(error), 'automatic_retry': False}, ensure_ascii=False))
        sys.exit(1)
