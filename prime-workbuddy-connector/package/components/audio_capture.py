"""Robot-to-PC audio over SSH, exposed as a loopback-only live WAV source for OBS."""
import argparse
import collections
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import secrets
import shlex
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import urllib.error

from audio_capture_core import Mixer, RATE, wav_header

BASE = Path(__file__).resolve().parent


def remote_command():
    core = (BASE / 'audio_capture_core.py').read_text(encoding='utf-8')
    remote = (BASE / 'audio_capture_remote.py').read_text(encoding='utf-8')
    loader = "import sys,types\nm=types.ModuleType('audio_capture_core')\n"
    loader += "exec(compile(" + repr(core) + ",'audio_capture_core','exec'),m.__dict__)\n"
    loader += "sys.modules[m.__name__]=m\nexec(compile(" + repr(remote) + ",'audio_capture_remote','exec'),{'__name__':'__main__'})"
    return '/usr/bin/python3 -B -u -c ' + shlex.quote(loader)


def open_capture(ssh, action, source):
    stdin, stdout, stderr = ssh.exec_command(remote_command(), timeout=20)
    # Keep stdin open while streaming: closing it is the remote capture stop signal.
    stdin.write(json.dumps(dict(action=action, source=source)) + '\n')
    stdin.flush()
    try:
        line = stdout.readline(65537)
        if len(line) > 65536:
            raise RuntimeError('音频采集回执过大')
        header = json.loads(line)
        if not header.get('ok'):
            raise RuntimeError(header.get('error', '机器人采集失败'))
        return stdin, stdout, stderr, header
    except Exception:
        stdin.channel.close()
        raise


class Feed:
    def __init__(self, source, gain):
        self.source, self.gain = source, gain
        self.condition = threading.Condition()
        self.chunks = collections.deque(maxlen=100)  # about two seconds, never a growing recording
        self.sequence = self.bytes_received = 0
        self.last_audio = None
        self.state, self.error, self.profile = 'connecting', '', None
        self.peak = 0
        self.clipped_fraction = 0
        self.stop = threading.Event()
        self.channel = None

    def publish(self, data):
        if not data:
            return
        samples = struct.unpack('<' + str(len(data)//2) + 'h', data)
        with self.condition:
            self.sequence += 1
            self.chunks.append((self.sequence, data))
            self.bytes_received += len(data)
            self.last_audio = time.monotonic()
            self.peak = max(abs(s) for s in samples) / 32768
            self.clipped_fraction = sum(abs(s) >= 32767 for s in samples) / len(samples)
            self.state, self.error = 'streaming', ''
            self.condition.notify_all()

    def status(self):
        with self.condition:
            age = None if self.last_audio is None else time.monotonic()-self.last_audio
            online = not self.stop.is_set() and self.state == 'streaming' and age is not None and age < 2
            return dict(state=self.state, online=online, source=self.source, gain=self.gain,
                        profile=self.profile, sample_rate=RATE, channels=1, format='s16le',
                        bytes_received=self.bytes_received, buffered_chunks=len(self.chunks),
                        peak=self.peak, peak_dbfs=round(20*math.log10(self.peak), 2) if self.peak else None,
                        clipped_fraction=self.clipped_fraction, capture_scope='speaker_loopback',
                        isolated_tts=False, audio_age_seconds=age, error=self.error)

    def set_gain(self, gain):
        if isinstance(gain, bool) or not isinstance(gain, (int, float)) or not math.isfinite(gain) or not .1 <= gain <= 10:
            raise ValueError('gain 必须在 0.1～10 之间')
        with self.condition:
            self.gain = gain

    def read_after(self, sequence):
        with self.condition:
            self.condition.wait_for(lambda: self.sequence > sequence or self.stop.is_set(), 1)
            return [(n, data) for n, data in self.chunks if n > sequence]

    def close(self):
        self.stop.set()
        if self.channel is not None:
            self.channel.close()
        with self.condition:
            self.condition.notify_all()

    def run(self):
        import ssh_transport
        # Passive capture may reconnect; no speaker/robot action is submitted or replayed.
        while not self.stop.is_set():
            try:
                ssh = ssh_transport.connect()  # verifies pinned SSH key, model and serial
                stdin, stdout, stderr, header = open_capture(ssh, 'stream', self.source)
                self.channel = stdin.channel
                self.profile = header['profile']
                mixer = Mixer(self.profile['channels'], self.profile['indexes'], self.gain)
                frame_bytes = RATE // 50 * self.profile['channels'] * 2
                while not self.stop.is_set():
                    data = stdout.read(frame_bytes)
                    if not data:
                        raise RuntimeError('机器人音频流已断开')
                    mixer.gain = self.gain
                    self.publish(mixer.feed(data))
            except Exception as error:
                with self.condition:
                    self.state, self.error = 'reconnecting', str(error)
                    self.chunks.clear()  # never replay buffered speech after reconnect
                    self.condition.notify_all()
            finally:
                if self.channel is not None:
                    self.channel.close()
                    self.channel = None
            self.stop.wait(3)
        self.state = 'stopped'


class AudioServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def make_handler(feed, token, metadata):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass  # URLs contain the local stream capability; do not log them

        def authorized(self):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            given = self.headers.get('X-Audio-Token', query.get('token', [''])[0])
            return (self.headers.get('Host') == '127.0.0.1:' + str(self.server.server_port)
                    and hmac.compare_digest(given, token))

        def json_reply(self, value, code=200):
            data = json.dumps(value).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if not self.authorized():
                return self.json_reply(dict(ok=False, error='Unauthorized'), 403)
            path = urllib.parse.urlsplit(self.path).path
            if path == '/gain':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 1024:
                        raise ValueError('参数长度无效')
                    value = json.loads(self.rfile.read(length))
                    if not isinstance(value, dict) or set(value) != {'gain'}:
                        raise ValueError('只接受 gain 参数')
                    feed.set_gain(value['gain'])
                    return self.json_reply(dict(ok=True, gain=feed.gain, restarted=False))
                except (ValueError, TypeError):
                    self.close_connection = True
                    return self.json_reply(dict(ok=False, error='gain 必须在 0.1～10 之间'), 400)
            if path != '/stop':
                return self.json_reply(dict(ok=False), 404)
            self.json_reply(dict(ok=True, stopped=True))
            feed.close()
            threading.Thread(target=self.server.shutdown, daemon=True).start()

        def do_GET(self):
            if not self.authorized():
                return self.json_reply(dict(ok=False, error='Unauthorized'), 403)
            path = urllib.parse.urlsplit(self.path).path
            if path == '/status':
                return self.json_reply(dict(ok=True, running=True, **metadata, **feed.status()))
            if path != '/audio.wav':
                return self.json_reply(dict(ok=False), 404)
            if not feed.status()['online']:
                return self.json_reply(dict(ok=False, error='Audio not ready'), 503)
            self.connection.settimeout(3)
            self.send_response(200)
            self.send_header('Content-Type', 'audio/wav')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            def send(data):
                self.wfile.write(('%x\r\n' % len(data)).encode() + data + b'\r\n')
                self.wfile.flush()
            try:
                send(wav_header())
                cursor = feed.sequence  # attach to live edge, never replay old speech
                while not feed.stop.is_set():
                    chunks = feed.read_after(cursor)
                    if not chunks and not feed.status()['online']:
                        break
                    for cursor, data in chunks:
                        send(data)
                self.wfile.write(b'0\r\n\r\n')
            except (OSError, socket.timeout):
                pass
            finally:
                self.close_connection = True
    return Handler


def context():
    from suite_common import HOST, SERIAL, MODEL, ROOT, SETTINGS_PATH, STATE, file_lock, atomic_json
    if MODEL != 'T1':
        raise ValueError('音频回传目前仅实现并验证 T1 的采集映射')
    return dict(host=HOST, serial=SERIAL, model=MODEL, suite_root=str(ROOT),
                settings_file=str(SETTINGS_PATH)), STATE / 'audio-capture-session.json', file_lock, atomic_json


def request(meta, action, payload=None):
    port = meta.get('port')
    if type(port) is not int or not 1 <= port <= 65535 or not isinstance(meta.get('token'), str):
        raise RuntimeError('音频实例信息无效')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request('http://127.0.0.1:%d/%s' % (port, action),
                                 data=json.dumps(payload).encode() if payload is not None else b'' if action == 'stop' else None,
                                 headers={'X-Audio-Token': meta['token'], 'Content-Type': 'application/json'})
    with opener.open(req, timeout=3) as response:
        value = json.loads(response.read(65537))
    return value


def status(meta_path, expected):
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return dict(ok=True, running=False, state='stopped')
    if any(meta.get(k) != v for k, v in expected.items()):
        raise RuntimeError('音频实例属于其他配置，未操作')
    try:
        value = request(meta, 'status')
    except urllib.error.URLError as error:
        if isinstance(error.reason, ConnectionRefusedError):
            return dict(ok=True, running=False, state='stopped')
        raise RuntimeError('音频实例状态未确认：' + str(error)) from error
    if value.get('run_id') != meta.get('run_id') or any(value.get(k) != v for k, v in expected.items()):
        raise RuntimeError('音频控制端口身份不匹配')
    value['stream_url'] = 'http://127.0.0.1:%d/audio.wav?token=%s' % (meta['port'], meta['token'])
    return value


def run_worker(source, gain, run_id):
    expected, meta_path, lock, atomic_json = context()
    token = secrets.token_hex(32)
    metadata = dict(**expected, run_id=run_id, pid=os.getpid())
    feed = Feed(source, gain)
    with AudioServer(('127.0.0.1', 0), make_handler(feed, token, metadata)) as server:
        atomic_json(meta_path, dict(**metadata, port=server.server_port, token=token))
        worker = threading.Thread(target=feed.run, daemon=True)
        worker.start()
        try:
            server.serve_forever(poll_interval=.2)
        finally:
            feed.close()
            worker.join(timeout=3)
            try:
                if json.loads(meta_path.read_text()).get('run_id') == run_id:
                    meta_path.unlink()
            except (OSError, ValueError):
                pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['check', 'start', 'status', 'stop', 'gain', '_run'])
    parser.add_argument('--source', choices=['speaker'], default='speaker')
    parser.add_argument('--gain', type=float, default=1)
    parser.add_argument('--run-id')
    args = parser.parse_args()
    if not math.isfinite(args.gain) or not .1 <= args.gain <= 10:
        raise ValueError('gain 必须在 0.1～10 之间')
    expected, meta_path, lock, atomic_json = context()
    if args.action == '_run':
        if not args.run_id:
            raise ValueError('Missing run id')
        run_worker(args.source, args.gain, args.run_id)
        return
    if args.action == 'check':
        import ssh_transport
        stdin, stdout, stderr, header = open_capture(ssh_transport.connect(), 'check', args.source)
        stdin.channel.close()
        print(json.dumps(dict(**header, **expected)))
        return
    if args.action == 'status':
        print(json.dumps(status(meta_path, expected)))
        return
    with lock('audio-capture-control'):
        current = status(meta_path, expected)
        if args.action == 'gain':
            if not current.get('running'):
                raise RuntimeError('音频回传未运行，请先启动')
            print(json.dumps(request(json.loads(meta_path.read_text()), 'gain', {'gain': args.gain})))
            return
        if args.action == 'stop':
            if not current.get('running'):
                print(json.dumps(dict(ok=True, stopped=True, already_stopped=True)))
                return
            print(json.dumps(request(json.loads(meta_path.read_text()), 'stop')))
            return
        if current.get('running'):
            if current['source'] != args.source or current['gain'] != args.gain:
                raise RuntimeError('音频回传已运行，切换采集模式或增益前请先停止')
            print(json.dumps(dict(**current, already_running=True)))
            return
        run_id = secrets.token_hex(24)
        command = [sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), '_run',
                   '--source', args.source, '--gain', str(args.gain), '--run-id', run_id]
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
        log_path = meta_path.with_suffix('.log')
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open('ab') as log:
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            current = status(meta_path, expected)
            if current.get('run_id') == run_id and current.get('online'):
                print(json.dumps(current))
                return
            if child.poll() is not None:
                raise RuntimeError('音频回传进程启动失败，请检查本机日志')
            time.sleep(.2)
        if current.get('run_id') == run_id:
            print(json.dumps(dict(**current, message='进程已启动，音频尚未就绪；请查询状态，不要重复启动')))
            return
        raise RuntimeError('启动结果未知，请先查询状态')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps(dict(ok=False, error=str(error)), ensure_ascii=False))
        sys.exit(1)
