"""Temporary RAM-only robot audio bridge; runs on the robot, never writes media files."""
import hmac
import json
import socket
import socketserver
import struct
import subprocess
import threading
import time

MODEL_ID = globals().get('SESSION_CONFIG', {}).get('model', 'q1')
APP_ID = f'workbuddy-{MODEL_ID}-audio-bridge'
RATE = 24000
MAX_BLOCK = 9600


def receive(sock, size):
    chunks = bytearray()
    while len(chunks) < size:
        block = sock.recv(size - len(chunks))
        if not block:
            raise EOFError('stream disconnected')
        chunks.extend(block)
    return bytes(chunks)


def send_json(sock, value):
    raw = json.dumps(value, ensure_ascii=False).encode('utf-8')
    sock.sendall(struct.pack('!I', len(raw)) + raw)


class Bridge:
    def __init__(self, config):
        self.config = config
        self.lock = threading.RLock()
        self.player = None
        self.connection = None
        self.stopped = False
        self.received_bytes = 0
        self.last_activity = time.monotonic()

    def status(self):
        with self.lock:
            return {'ok': True, 'app_id': APP_ID, 'version': 3, 'serial': self.config['serial'],
                    'sink': 'multiplay_def', 'sample_rate': RATE, 'channels': 1,
                    'playing': bool(self.player and self.player.poll() is None),
                    'received_bytes': self.received_bytes, 'robot_files_uploaded': 0}

    def stop(self):
        with self.lock:
            self.stopped = True
            proc, conn = self.player, self.connection
            if proc and proc.poll() is None:
                proc.terminate()
            if conn:
                try:
                    conn.shutdown(socket.SHUT_RD)
                except OSError:
                    pass
        return {'ok': True, 'stop_requested': proc is not None, 'app_id': APP_ID}


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        bridge = self.server.bridge
        sock = self.request
        sock.settimeout(3)
        proc = None
        try:
            size = struct.unpack('!I', receive(sock, 4))[0]
            if size < 2 or size > 4096:
                return
            header = json.loads(receive(sock, size))
            if not isinstance(header, dict) or not hmac.compare_digest(str(header.get('token', '')), bridge.config['token']):
                send_json(sock, {'ok': False, 'error': 'authentication failed'})
                return
            bridge.last_activity = time.monotonic()
            command = header.get('command')
            if command == 'status':
                send_json(sock, bridge.status())
                return
            if command in ('stop', 'shutdown'):
                send_json(sock, bridge.stop())
                if command == 'shutdown':
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if command != 'play' or header.get('format') != 's16le' or header.get('rate') != RATE or header.get('channels') != 1:
                send_json(sock, {'ok': False, 'error': 'unsupported command or format'})
                return
            with bridge.lock:
                if bridge.player is not None:
                    send_json(sock, {'ok': False, 'error': 'another WorkBuddy audio stream is active'})
                    return
                proc = subprocess.Popen(['/usr/bin/aplay', '-q', '-D', 'multiplay_def', '-t', 'raw',
                                         '-f', 'S16_LE', '-r', str(RATE), '-c', '1', '-B', '100000', '-F', '20000'],
                                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                bridge.player, bridge.connection = proc, sock
                bridge.stopped = False
                bridge.received_bytes = 0
            send_json(sock, {'ok': True, 'started': True, 'app_id': APP_ID})
            while not bridge.stopped:
                size = struct.unpack('!I', receive(sock, 4))[0]
                if size == 0:
                    break
                if size > MAX_BLOCK or size % 2:
                    raise ValueError('invalid PCM block')
                data = receive(sock, size)
                if proc.poll() is not None:
                    raise RuntimeError('ALSA player exited before end of stream')
                proc.stdin.write(data)
                proc.stdin.flush()
                bridge.received_bytes += len(data)
                bridge.last_activity = time.monotonic()
            proc.stdin.close()
            try:
                code = proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                code = proc.wait(timeout=1)
            error = proc.stderr.read(2048).decode('utf-8', errors='replace')
            send_json(sock, {'ok': code == 0 or bridge.stopped, 'app_id': APP_ID,
                             'completed': code == 0 and not bridge.stopped, 'interrupted': bridge.stopped,
                             'received_bytes': bridge.received_bytes, 'player_exit_code': code, 'error': error,
                             'audibility_verified': False})
        except (EOFError, OSError, ValueError, RuntimeError, struct.error) as error:
            try:
                send_json(sock, {'ok': False, 'error': str(error), 'app_id': APP_ID,
                                 'received_bytes': bridge.received_bytes, 'automatic_retry': False})
            except OSError:
                pass
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1)
                for pipe in (proc.stdin, proc.stderr):
                    if pipe:
                        try:
                            pipe.close()
                        except (OSError, ValueError):
                            pass
                with bridge.lock:
                    if bridge.player is proc:
                        bridge.player = bridge.connection = None


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def run(config):
    with Server((config['host'], config['port']), Handler) as server:
        server.bridge = Bridge(config)
        def expire():
            while True:
                time.sleep(10)
                if not server.bridge.player and time.monotonic() - server.bridge.last_activity > 1800:
                    server.shutdown()
                    return
        threading.Thread(target=expire, daemon=True).start()
        server.serve_forever(poll_interval=0.2)
        server.bridge.stop()


if __name__ == '__main__':
    run(SESSION_CONFIG)
