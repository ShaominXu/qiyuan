"""Authenticated loopback channel leases over the service's shared SSH transport.

The binary bridge keeps media and SFTP out of the operation/JSON request path.
Exec streams retain independent stdout/stderr and the remote exit status.
"""
import contextlib
import hmac
import io
import json
import select
import socket
import socketserver
import struct
import threading
from collections import deque

MAX_FRAME = 2 * 1024 * 1024


def exact(sock, size):
    data = bytearray()
    while len(data) < size:
        block = sock.recv(size - len(data))
        if not block:
            raise EOFError('Channel closed')
        data.extend(block)
    return bytes(data)


def send_frame(sock, kind, data=b''):
    sock.sendall(kind + struct.pack('!I', len(data)) + data)


def frame(sock):
    header = exact(sock, 5)
    size = struct.unpack('!I', header[1:])[0]
    if size > MAX_FRAME:
        raise ValueError('Channel frame exceeded limit')
    return header[:1], exact(sock, size)


def bridge_server(service):
    import ssh_transport
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            remote = None
            counted = False
            try:
                self.request.settimeout(5)
                # Read without buffering, so the following raw stream is preserved.
                line = bytearray()
                while not line.endswith(b'\n') and len(line) <= 1048576:
                    line.extend(exact(self.request, 1))
                spec = json.loads(line)
                if not hmac.compare_digest(spec.get('token', ''), service.token) or spec.get('instance_id') != service.instance:
                    raise ValueError('Invalid channel lease')
                with service.lock:
                    if service.stopping or service.channels >= 32:
                        raise RuntimeError('Session busy / draining')
                    service.channels += 1
                    counted = True
                ssh = ssh_transport.connect()
                mode = spec['mode']
                if mode == 'tcp':
                    port = spec['port']
                    if type(port) is not int or port not in ssh_transport.PORTS:
                        raise ValueError('Unsupported channel port')
                    remote = ssh.get_transport().open_channel('direct-tcpip', ('127.0.0.1', port), ('127.0.0.1', 0), timeout=8)
                elif mode in ('exec', 'sftp'):
                    remote = ssh.get_transport().open_session(timeout=10)
                    if mode == 'sftp':
                        remote.invoke_subsystem('sftp')
                    else:
                        remote.exec_command(spec['command'])
                else:
                    raise ValueError('Invalid channel mode')
                self.request.sendall(b'{"ok":true}\n')
                self.request.settimeout(None)
                if mode == 'exec':
                    remote.settimeout(1)
                    stopped = threading.Event()
                    def receive_stdin():
                        try:
                            while not stopped.is_set():
                                kind, data = frame(self.request)
                                if kind == b'i':
                                    remote.sendall(data)
                                elif kind == b'w':
                                    remote.shutdown_write()
                                elif kind == b'c':
                                    break
                                else:
                                    raise ValueError('Invalid channel frame')
                        except (OSError, EOFError, ValueError):
                            pass
                        finally:
                            if not stopped.is_set():
                                remote.close()
                    threading.Thread(target=receive_stdin, daemon=True).start()
                    # Paramiko may mark a completed channel closed before the
                    # buffered output and exit status have been forwarded.
                    while True:
                        sent = False
                        if remote.recv_ready():
                            send_frame(self.request, b'o', remote.recv(65536)); sent = True
                        if remote.recv_stderr_ready():
                            send_frame(self.request, b'e', remote.recv_stderr(65536)); sent = True
                        if remote.exit_status_ready() and not remote.recv_ready() and not remote.recv_stderr_ready():
                            send_frame(self.request, b'x', str(remote.recv_exit_status()).encode())
                            break
                        if not sent:
                            stopped.wait(.01)
                    stopped.set()
                else:
                    remote.settimeout(10)
                    self.request.settimeout(10)
                    while not remote.closed:
                        ready, _, _ = select.select([self.request, remote], [], [], 1)
                        for source in ready:
                            data = source.recv(65536)
                            if not data:
                                return
                            (remote if source is self.request else self.request).sendall(data)
            except Exception as error:
                if remote is None:
                    try:
                        self.request.sendall((json.dumps({'ok': False, 'error': str(error)}) + '\n').encode())
                    except OSError:
                        pass
            finally:
                if remote:
                    remote.close()
                if counted:
                    with service.lock:
                        service.channels -= 1
                        service.last_used = __import__('time').monotonic()
    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = False
    return Server(('127.0.0.1', 0), Handler)


def channel_socket(meta, mode, **spec):
    sock = socket.create_connection(('127.0.0.1', meta['channel_port']), timeout=125)
    try:
        sock.sendall((json.dumps({'token': meta['token'], 'instance_id': meta['instance_id'], 'mode': mode, **spec}) + '\n').encode())
        raw = bytearray()
        while not raw.endswith(b'\n') and len(raw) < 65536:
            raw.extend(exact(sock, 1))
        result = json.loads(raw)
        if not result.get('ok'):
            raise RuntimeError(result.get('error', 'Channel failed'))
        sock.settimeout(None)
        return sock
    except BaseException:
        sock.close()
        raise


class Pipe(io.RawIOBase):
    def __init__(self):
        self.condition = threading.Condition()
        self.blocks = deque()
        self.size = 0
        self.ended = False
        self.timeout = None
    def feed(self, data):
        with self.condition:
            if self.size + len(data) > 4 * 1024 * 1024:
                raise RuntimeError('Exec stream overflow')
            self.blocks.append(data); self.size += len(data)
            self.condition.notify_all()
    def end(self):
        with self.condition:
            self.ended = True; self.condition.notify_all()
    def readable(self):
        return True
    def readinto(self, destination):
        with self.condition:
            if not self.condition.wait_for(lambda: self.blocks or self.ended, timeout=self.timeout):
                raise TimeoutError('Remote channel read timed out')
            if not self.blocks:
                return 0
            data = self.blocks.popleft()
            size = min(len(destination), len(data))
            destination[:size] = data[:size]
            if size < len(data):
                self.blocks.appendleft(data[size:])
            self.size -= size
            return size


class ChannelFile:
    def __init__(self, channel, buffer, writing=False):
        self.channel, self.buffer, self.writing = channel, buffer, writing
    def read(self, size=-1):
        return self.buffer.read(size)
    def readline(self, size=-1):
        return self.buffer.readline(size).decode('utf-8', errors='replace')
    def write(self, value):
        self.channel.sendall(value.encode() if isinstance(value, str) else value)
        return len(value)
    def flush(self):
        pass
    def __iter__(self):
        return self
    def __next__(self):
        line = self.readline()
        if not line:
            raise StopIteration
        return line
    def close(self):
        if self.writing:
            self.channel.shutdown_write()
    def __enter__(self):
        return self
    def __exit__(self, *_):
        self.close()


class ExecChannel:
    def __init__(self, meta):
        self.meta = meta
        self.sock = None
        self.closed = False
        self.timeout = None
        self.exit_event = threading.Event()
        self.exit_status = -1
        self.stdout, self.stderr = Pipe(), Pipe()
        self.out, self.err = io.BufferedReader(self.stdout), io.BufferedReader(self.stderr)
        self.combine = False
        self.write_lock = threading.Lock()
    def set_combine_stderr(self, value):
        self.combine = value
    def exec_command(self, command):
        self.sock = channel_socket(self.meta, 'exec', command=command)
        def reader():
            try:
                while True:
                    kind, data = frame(self.sock)
                    if kind == b'o':
                        self.stdout.feed(data)
                    elif kind == b'e':
                        (self.stdout if self.combine else self.stderr).feed(data)
                    elif kind == b'x':
                        self.exit_status = int(data); break
            except (OSError, EOFError, ValueError, RuntimeError):
                pass
            finally:
                self.stdout.end(); self.stderr.end(); self.exit_event.set()
        threading.Thread(target=reader, daemon=True).start()
    def sendall(self, data):
        with self.write_lock:
            send_frame(self.sock, b'i', data)
    def shutdown_write(self):
        with self.write_lock:
            if self.sock and not self.closed:
                send_frame(self.sock, b'w')
    def makefile(self, mode='r', *args):
        return ChannelFile(self, self.out, 'w' in mode)
    def makefile_stderr(self, mode='r', *args):
        return ChannelFile(self, self.err)
    def recv_exit_status(self):
        if not self.exit_event.wait(self.timeout):
            raise TimeoutError('Remote exit status unknown')
        return self.exit_status
    def settimeout(self, value):
        self.timeout = value
        self.stdout.timeout = value
        self.stderr.timeout = value
    def close(self):
        if self.sock and not self.closed:
            self.closed = True
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock.close()
    def __enter__(self):
        return self
    def __exit__(self, *_):
        self.close()


class RawChannel:
    def __init__(self, sock):
        self.sock = sock
        self.closed = False
    def send(self, data):
        return self.sock.send(data)
    def sendall(self, data):
        return self.sock.sendall(data)
    def recv(self, size):
        return self.sock.recv(size)
    def makefile(self, mode="rb", *args, **kwargs):
        return self.sock.makefile(mode, *args, **kwargs)
    def settimeout(self, value):
        self.sock.settimeout(value)
    def gettimeout(self):
        return self.sock.gettimeout()
    def get_name(self):
        return 'prime-session-channel'
    def close(self):
        self.closed = True; self.sock.close()
    @property
    def active(self):
        return not self.closed
    def fileno(self):
        return self.sock.fileno()
    def __enter__(self):
        return self
    def __exit__(self, *_):
        self.close()


class SharedSSH:
    def __init__(self, meta):
        self.meta = meta
    def get_transport(self):
        return self
    def is_active(self):
        return True  # Channel creation revalidates the live authenticated owner.
    def open_session(self, timeout=10):
        channel = ExecChannel(self.meta); channel.settimeout(timeout)
        return channel
    def open_channel(self, kind, destination, origin, timeout=8):
        if kind != 'direct-tcpip':
            raise ValueError('Unsupported channel')
        channel = RawChannel(channel_socket(self.meta, 'tcp', port=destination[1]))
        channel.settimeout(timeout)
        return channel
    def exec_command(self, command, timeout=None, get_pty=False):
        channel = ExecChannel(self.meta); channel.settimeout(timeout)
        channel.exec_command(command)
        return channel.makefile('w'), channel.makefile('r'), channel.makefile_stderr('r')
    def open_sftp(self):
        import paramiko
        return paramiko.SFTPClient(RawChannel(channel_socket(self.meta, 'sftp')))
    def close(self):
        pass  # A borrower cannot close the owner transport.
