"""Local-only, read-only viewer for the robot's existing RTSP camera."""
import argparse
import io
import html
import ipaddress
import json
import os
import secrets
import select
import socket
import sys
import threading
import uuid
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from suite_common import HOST, SERIAL, SETTINGS, STATE, ROOT as SUITE_ROOT, identity, atomic_json, VIDEO_APP_ID, CAMERA, MODEL_ID

APP_ID = VIDEO_APP_ID
CAMERA_PORT = int(SETTINGS.get('camera_local_port', 8765))
RTSP_PORT = 2554
from video_broker_state import broker_directory


def video_rotation(host):
    """Read only the local orientation set after an accepted camera-servo request."""
    try:
        raw = (STATE / 'camera-orientation.json').read_bytes()
        if len(raw) > 2048:
            return 0
        config = json.loads(raw)
        if (config.get('app_id') != f'qiyuan-{MODEL_ID}-camera-orientation'
                or config.get('host') != host or config.get('serial') != SERIAL
                or config.get('camera') != CAMERA):
            return 0
        rotation = config.get('rotation_degrees')
        return rotation if type(rotation) is int and rotation in (0, 180) else 0
    except (OSError, ValueError, AttributeError):
        return 0


class IdentityMismatch(Exception):
    pass


def decoded_frames(source,stream):
    import av
    last_frame=time.monotonic()
    for packet in source.demux(stream):
        try:
            frames=packet.decode()
        except av.error.InvalidDataError:
            # Joining live H.264 mid-GOP can precede SPS/PPS or a usable keyframe.
            # Keep this connection long enough to receive the next usable frame.
            if time.monotonic()-last_frame>15:
                raise
            continue
        for frame in frames:
            last_frame=time.monotonic()
            yield frame


def verify_robot(host, refresh=False):
    if host != HOST:
        raise IdentityMismatch('机器人地址与已配置身份不匹配')
    try:
        return identity(check_firmware=False, refresh=refresh)
    except RuntimeError as error:
        if 'SN' in str(error) or '型号' in str(error):
            raise IdentityMismatch(str(error)) from error
        raise


class CameraFeed:
    def __init__(self, host, run_id=''):
        self.host = host
        self.run_id = run_id
        from ssh_transport import forward_port
        self.url = f'rtsp://127.0.0.1:{forward_port(RTSP_PORT)}/live_{CAMERA}'
        self.condition = threading.Condition()
        self.stop_event = threading.Event()
        self.worker = None
        self.leases = {}
        self.idle_since = time.monotonic()
        self.upstream_connections = 0
        self.state = 'stopped'
        self.error = ''
        self.latest = None
        self.sequence = 0
        self.received_at = 0.0
        self.width = self.height = 0
        self.image_rotation_degrees = 0
        self.times = deque(maxlen=30)

    def acquire(self, identifier, ttl=None):
        with self.condition:
            self.leases[identifier] = None if ttl is None else time.monotonic() + ttl
        self.start()

    def release(self, identifier):
        with self.condition:
            self.leases.pop(identifier, None)
            if not self.leases:
                self.idle_since = time.monotonic()

    def reap(self):
        with self.condition:
            now = time.monotonic()
            expired = [key for key, expiry in self.leases.items() if expiry is not None and expiry < now]
            for key in expired:
                self.leases.pop(key)
            if expired and not self.leases:
                self.idle_since = now
            if not self.leases and now - self.idle_since > 15:
                self.stop()

    def start(self):
        with self.condition:
            if self.worker and self.worker.is_alive():
                return not self.stop_event.is_set()
            self.stop_event.clear()
            self.state, self.error = 'connecting', ''
            self.latest = None
            self.times.clear()
            self.worker = threading.Thread(target=self._read, name='robot-camera', daemon=True)
            self.worker.start()
            return True

    def stop(self):
        with self.condition:
            self.stop_event.set()
            self.state = 'stopped'
            self.latest = None
            self.condition.notify_all()

    def status(self):
        with self.condition:
            age = time.monotonic() - self.received_at if self.received_at else None
            online = self.state == 'streaming' and age is not None and age < 3
            fps = (len(self.times) - 1) / (self.times[-1] - self.times[0]) if len(self.times) > 1 and self.times[-1] > self.times[0] else 0
            return {'app_id': APP_ID, 'host': self.host, 'serial': SERIAL,
                    'run_id': self.run_id, 'suite_root': str(SUITE_ROOT),
                    'subscribers': len(self.leases), 'upstream_connections': self.upstream_connections,
                    'camera': CAMERA, 'state': self.state, 'online': online,
                    'error': self.error, 'frames': self.sequence,
                    'width': self.width, 'height': self.height,
                    'fps': round(fps, 1), 'frame_age_seconds': round(age, 2) if age is not None else None,
                    'image_rotation_degrees': self.image_rotation_degrees}

    def _read(self):
        import av
        from PIL import Image
        backoff = 2
        rotation, rotation_checked = 0, 0.0
        try:
            while not self.stop_event.is_set():
                try:
                    with self.condition:
                        self.state, self.error = 'connecting', ''
                    verify_robot(self.host, refresh=self.upstream_connections > 0)
                    # All robot operations here are GetRobotState and RTSP reads.
                    self.upstream_connections += 1
                    with av.open(self.url, options={'rtsp_transport': 'tcp', 'analyzeduration': '1000000', 'probesize': '32768'}, timeout=(8, 5)) as source:
                        stream = source.streams.video[0]
                        stream.codec_context.thread_count = 2
                        for frame in decoded_frames(source,stream):
                            if self.stop_event.is_set():
                                break
                            if time.monotonic() - rotation_checked >= 0.5:
                                rotation, rotation_checked = video_rotation(self.host), time.monotonic()
                            pixels = frame.to_image()
                            if rotation == 180:
                                pixels = pixels.transpose(Image.Transpose.ROTATE_180)
                            image = io.BytesIO()
                            pixels.save(image, format='JPEG', quality=82)
                            with self.condition:
                                if self.stop_event.is_set():
                                    break
                                self.latest = image.getvalue()
                                self.width, self.height = frame.width, frame.height
                                self.image_rotation_degrees = rotation
                                self.sequence += 1
                                self.received_at = time.monotonic()
                                self.times.append(self.received_at)
                                self.state, self.error = 'streaming', ''
                                self.condition.notify_all()
                            backoff = 2
                    if not self.stop_event.is_set():
                        raise ConnectionError('摄像头视频流已结束')
                except IdentityMismatch as error:
                    with self.condition:
                        self.state, self.error, self.latest = 'error', str(error), None
                        self.condition.notify_all()
                    break
                except Exception as error:
                    if self.stop_event.is_set():
                        break
                    with self.condition:
                        self.state, self.error, self.latest = 'reconnecting', str(error), None
                        self.times.clear()
                        self.condition.notify_all()
                    self.stop_event.wait(backoff)
                    backoff = min(backoff * 2, 10)
        finally:
            with self.condition:
                if self.stop_event.is_set():
                    self.state = 'stopped'
                self.condition.notify_all()


def make_handler(feed, token):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass

        def valid_host(self):
            return self.headers.get('Host', '') in {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}

        def common_headers(self, kind):
            self.send_header('Content-Type', kind)
            self.send_header('Cache-Control', 'no-store, max-age=0')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'")

        def respond(self, status, body, kind='application/json; charset=utf-8', headers=None):
            if isinstance(body, dict):
                body = json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.common_headers(kind)
            for name, value in (headers or {}).items():
                self.send_header(name, str(value))
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.valid_host():
                self.respond(403, {'error': 'Local access only'})
                return
            path = self.path.split('?', 1)[0]
            if path == '/':
                body = ((ROOT / 'index.html').read_text(encoding='utf-8')
                        .replace('__SESSION_TOKEN__', token)
                        .replace('__ROBOT_HOST__', html.escape(HOST))
                        .replace('__ROBOT_SERIAL__', html.escape(SERIAL)).encode('utf-8'))
                self.respond(200, body, 'text/html; charset=utf-8')
            elif path == '/app.js':
                self.respond(200, (ROOT / 'app.js').read_bytes(), 'text/javascript; charset=utf-8')
            elif path == '/broadcast':
                self.respond(200, (ROOT / 'broadcast.html').read_bytes(), 'text/html; charset=utf-8')
            elif path == '/broadcast.js':
                self.respond(200, (ROOT / 'broadcast.js').read_bytes(), 'text/javascript; charset=utf-8')
            elif path == '/api/status':
                self.respond(200, feed.status())
            elif path == '/frame.jpg':
                feed.acquire('frame-readers', ttl=15)
                with feed.condition:
                    frame = feed.latest
                    age = time.monotonic() - feed.received_at
                    sequence = feed.sequence
                if frame is None or age >= 3:
                    self.respond(503, {'error': 'No current video frame'})
                else:
                    self.respond(200, frame, 'image/jpeg',
                                 {'X-Frame-Sequence': sequence, 'X-Frame-Age': round(age, 3)})
            elif path == '/stream.mjpg':
                self.stream_frames()
            else:
                self.respond(404, {'error': 'Not found'})

        def stream_frames(self):
            subscription = 'stream:' + uuid.uuid4().hex
            feed.acquire(subscription)
            self.connection.settimeout(5)
            self.send_response(200)
            self.common_headers('multipart/x-mixed-replace; boundary=robotframe')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True
            last = -1
            try:
                while not feed.stop_event.is_set():
                    if select.select([self.connection], [], [], 0)[0] and self.connection.recv(1, socket.MSG_PEEK) == b'':
                        break
                    with feed.condition:
                        feed.condition.wait_for(lambda: (feed.latest is not None and feed.sequence != last) or feed.stop_event.is_set() or feed.state == 'error', timeout=1)
                        if feed.stop_event.is_set() or feed.state == 'error':
                            break
                        sequence, frame = feed.sequence, feed.latest
                        if sequence == last or frame is None or time.monotonic() - feed.received_at >= 3:
                            continue
                    self.wfile.write(b'--robotframe\r\nContent-Type: image/jpeg\r\nContent-Length: ' + str(len(frame)).encode() + b'\r\n\r\n' + frame + b'\r\n')
                    self.wfile.flush()
                    last = sequence
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
                pass
            finally:
                feed.release(subscription)

        def do_POST(self):
            if not self.valid_host() or self.headers.get('X-Viewer-Token') != token:
                self.respond(403, {'error': 'Invalid local session'})
                return
            if self.headers.get('Content-Length', '0') != '0':
                self.respond(400, {'error': 'Request body is not supported'})
                self.close_connection = True
                return
            lease = self.headers.get('X-Video-Lease', 'cli')
            if self.path == '/api/start':
                feed.acquire(lease, ttl=15)
                if not feed.start():
                    self.respond(409, {'error': '上一次连接正在关闭，请稍后再点继续'})
                else:
                    self.respond(200, {'ok': True})
            elif self.path == '/api/stop':
                feed.release(lease)
                self.respond(200, {'ok': True})
            elif self.path == '/api/quit':
                feed.release(lease)
                if feed.leases:
                    self.respond(409, {'error': '其他视频订阅仍在使用，未关闭共享服务'})
                    return
                feed.stop()
                self.respond(200, {'ok': True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self.respond(404, {'error': 'Not found'})
    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default=HOST)
    parser.add_argument('--port', type=int, default=CAMERA_PORT)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--lease-id', default='cli')
    args = parser.parse_args()
    if ipaddress.ip_address(args.host).version != 4:
        parser.error('机器人地址须为 IPv4')
    if not 0 <= args.port <= 65535:
        parser.error('本地端口无效')
    if args.host != HOST:
        parser.error('视频地址和端口必须与 suite-settings.json 一致')
    # Dependency failure is visible before a listener is created.
    import av
    from PIL import Image
    token = secrets.token_hex(24)
    feed = CameraFeed(args.host, args.run_id)
    try:
        server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(feed, token))
    except OSError:
        server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(feed, token))
    server.daemon_threads = True
    session = broker_directory() / 'video-session.json'
    atomic_json(session, {'app_id': APP_ID, 'run_id': args.run_id, 'token': token,
                         'host': HOST, 'serial': SERIAL, 'port': server.server_port,
                         'suite_root': str(SUITE_ROOT), 'pid': os.getpid()})
    print(json.dumps({'app_id': APP_ID, 'local_url': f'http://127.0.0.1:{server.server_port}', 'robot_host': args.host}), flush=True)
    feed.acquire(args.lease_id, ttl=15)
    def reap():
        while True:
            time.sleep(1)
            feed.reap()
    threading.Thread(target=reap, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        feed.stop()
        if feed.worker:
            feed.worker.join(timeout=10)
        server.server_close()
        try:
            if json.loads(session.read_text(encoding='utf-8')).get('run_id') == args.run_id:
                session.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


if __name__ == '__main__':
    main()
