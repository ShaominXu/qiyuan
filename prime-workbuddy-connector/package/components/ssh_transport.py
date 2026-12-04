import atexit
import contextlib
import http.client
import json
import select
import socketserver
import sys
import threading

from suite_common import HOST, SERIAL, RPC_PORT, MODEL, SETTINGS
import os

PORTS = frozenset((50091, 1883, 2554, 6001))
_client = None
connection_count = 0
_lock = threading.RLock()
_servers = {}
active_forwards = 0


def rpc_client(ssh):
    channel = ssh.get_transport().open_channel('direct-tcpip', ('127.0.0.1', RPC_PORT), ('127.0.0.1', 0), timeout=8)
    channel.settimeout(20)
    client = http.client.HTTPConnection('127.0.0.1', RPC_PORT, timeout=20)
    client.sock = channel
    return client


def verify_identity(ssh, check_firmware=False):
    client = rpc_client(ssh)
    try:
        body = json.dumps({'service_name': '/aimdk_5Fmsgs/srv/GetRobotState', 'service_type': 'GetRobotState', 'data': '{}'}).encode()
        client.request('POST', '/rpc/interface.ProductionTesterSrv/Call', body, {'Content-Type': 'application/json'})
        response = client.getresponse()
        raw = response.read(1048577)
        if response.status != 200 or len(raw) > 1048576:
            raise RuntimeError('SSH 内部身份查询失败')
        outer = json.loads(raw)
        data = outer.get('data')
        if isinstance(data, str):
            data = json.loads(data)
        if outer.get('code') != 1000 or not isinstance(data, dict) or data.get('series') != MODEL or data.get('sn') != SERIAL:
            raise RuntimeError('机器人型号或 SN 不匹配')
        header = data.get('header', {})
        if header.get('code', header.get('header', {}).get('code', 0)) != 0:
            raise RuntimeError('机器人身份查询被拒绝')
        # Authentication verifies the device identity, without a firmware allowlist.
        ssh.get_transport()._prime_robot_identity = dict(data)
        return data
    except BaseException:
        ssh.get_transport()._prime_robot_identity = None
        raise
    finally:
        client.close()


def connection_identity(ssh=None, refresh=False):
    """Identity belongs to a verified transport, never to a global device cache."""
    if ssh is None:
        count_before = connection_count
        ssh = connect()
        # Establishing a new owner already obtained a fresh identity. A query
        # in that same call must not immediately request it a second time.
        refresh = refresh and connection_count == count_before
    from session_channels import SharedSSH
    if isinstance(ssh, SharedSSH):
        from session_client import request
        import uuid
        value = request(ssh.meta, 'POST', '/v1/operations', {
            'request_id': str(uuid.uuid4()), 'action': 'identity',
            'input': {'refresh': refresh}, 'timeout': 20}, timeout=25)
        if not value.get('ok'):
            raise RuntimeError(value.get('error', '连接身份查询失败'))
        return value['result']
    with _lock:
        transport = ssh.get_transport()
        if not transport or not transport.is_active():
            raise RuntimeError('SSH 连接已失效，不能复用身份')
        data = getattr(transport, '_prime_robot_identity', None)
        if refresh or not isinstance(data, dict):
            data = verify_identity(ssh)
        if data.get('series') != MODEL or data.get('sn') != SERIAL:
            raise RuntimeError('机器人型号或 SN 不匹配')
        return dict(data)


def connect():
    if os.environ.get('PRIME_SESSION_OWNER') != '1' and os.environ.get('PRIME_SESSION_MODE') != 'legacy' and SETTINGS.get('python_path'):
        from session_client import ensure
        from session_channels import SharedSSH
        return SharedSSH(ensure())
    global _client, connection_count
    with _lock:
        if _client and _client.get_transport() and _client.get_transport().is_active():
            return _client
        if _client:
            _client.close()
            _client = None
        import credentials
        profile = credentials.load_profile()
        if not profile:
            raise RuntimeError('请运行 prime-cli auth 完成 SSH 认证')
        candidate = credentials._connect(profile)
        try:
            verify_identity(candidate)
            candidate.get_transport().set_keepalive(10)
        except Exception:
            candidate.close()
            raise
        _client = candidate
        connection_count += 1
        return _client


@contextlib.contextmanager
def tcp_connection(port, timeout=8):
    if port not in PORTS:
        raise ValueError('不允许转发该端口')
    ssh = connect()
    channel = ssh.get_transport().open_channel('direct-tcpip', ('127.0.0.1', port), ('127.0.0.1', 0), timeout=timeout)
    try:
        channel.settimeout(timeout)
        yield channel
    finally:
        channel.close()


class ForwardServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False


class ForwardHandler(socketserver.BaseRequestHandler):
    def handle(self):
        global active_forwards
        with _lock:
            active_forwards += 1
        try:
            with tcp_connection(self.server.robot_port, timeout=20) as channel:
                while True:
                    ready, _, _ = select.select([self.request, channel], [], [], 1)
                    if not channel.active:
                        break
                    for source in ready:
                        data = source.recv(65536)
                        if not data:
                            return
                        (channel if source is self.request else self.request).sendall(data)
        except Exception as error:
            print('SSH 转发失败：' + type(error).__name__ + ': ' + str(error), file=sys.stderr, flush=True)
        finally:
            with _lock:
                active_forwards -= 1


def forward_port(port):
    if port not in PORTS:
        raise ValueError('不允许转发该端口')
    with _lock:
        if port not in _servers:
            server = ForwardServer(('127.0.0.1', 0), ForwardHandler)
            server.robot_port = port
            _servers[port] = server
            threading.Thread(target=server.serve_forever, daemon=True).start()
        return _servers[port].server_address[1]


def close():
    global _client
    for server in list(_servers.values()):
        server.shutdown()
        server.server_close()
    _servers.clear()
    if _client:
        _client.close()
        _client = None


atexit.register(close)


def worker_action(request):
    action = request.get('action')
    if action == 'ready':
        connect()
        return None
    if action == 'q1_speech_resource':
        if MODEL != 'Q1':
            raise ValueError('讲话资源检查仅支持 Q1')
        from q1_speech_resource import inspect
        return inspect(connect(), (request.get('input') or {}).get('variant', 'A'))
    if MODEL != 'T1':
        raise ValueError('此 SSH 操作仅支持 T1')
    if action == 't1_motion_profile':
        from t1_motion_profile import inspect
        return inspect(connect())
    if action == 't1_speech_resource':
        from t1_speech_resource import inspect
        return inspect(connect(), (request.get('input') or {}).get('motion_id', 2024))
    if action == 'native_transform':
        from native_transform import execute
        operation = execute
    elif action == 'head_servo':
        from head_servo import align
        operation = align
    else:
        raise ValueError('unsupported request')
    return operation(request.get('input'), ssh=connect())


if __name__ == '__main__':
    print(json.dumps({'host': '127.0.0.1', 'ports': {str(port): forward_port(port) for port in (50091, 1883)}}), flush=True)
    for line in sys.stdin:
        request = None
        try:
            request = json.loads(line)
            result = worker_action(request)
            print(json.dumps({'id': request['id'], 'ok': True, 'result': result}), flush=True)
        except Exception as error:
            print(json.dumps({'id': request.get('id') if isinstance(request, dict) else None, 'ok': False, 'error': str(error)}), flush=True)
