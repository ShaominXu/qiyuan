"""Shared, required robot identity and local state for all portable components."""
from pathlib import Path
import contextlib
import http.client
import ipaddress
import json
import os
import secrets
import time

ROOT = Path(__file__).resolve().parents[1]
SETTINGS_PATH = Path(os.environ.get('QIYUAN_SUITE_SETTINGS', ROOT / 'suite-settings.json')).resolve()
try:
    SETTINGS = json.loads(SETTINGS_PATH.read_text(encoding='utf-8-sig'))
except (OSError, ValueError) as error:
    raise RuntimeError('请先运行 prime-cli setup，填写 IP、SN 并完成本机配置') from error
LEGACY_MODEL = {'workbuddy-q1-robot-suite': 'Q1', 'workbuddy-t1-robot-suite': 'T1'}.get(SETTINGS.get('app_id'))
MODEL = str(SETTINGS.get('robot_model', LEGACY_MODEL or 'Q1')).upper()
if MODEL not in ('Q1', 'T1') or (LEGACY_MODEL and LEGACY_MODEL != MODEL):
    raise RuntimeError('配置中的机器人型号无效或不一致')
if os.environ.get('QIYUAN_ROBOT_MODEL', MODEL) != MODEL:
    raise RuntimeError('CLI 与本机组件的机器人型号不一致')
MODEL_ID = MODEL.lower()
VIDEO_APP_ID = f'qiyuan-{MODEL_ID}-local-video'
CAMERA = 'head_stereo_left' if MODEL == 'T1' else 'head_monocular_centra'

HOST = str(SETTINGS.get('robot_host', '')).strip()
SERIAL = str(SETTINGS.get('expected_serial', '')).strip()
if not HOST or not SERIAL:
    raise RuntimeError('机器人 IP 与序列号 SN 必须填写，没有默认值')
if ipaddress.ip_address(HOST).version != 4:
    raise RuntimeError('机器人地址必须是 IPv4')
RPC_PORT = int(SETTINGS.get('robot_rpc_port', 50091))
if not 1 <= RPC_PORT <= 65535:
    raise RuntimeError('RPC 端口无效')
if os.environ.get('QIYUAN_ROBOT_HOST', HOST).strip() != HOST or os.environ.get('QIYUAN_EXPECTED_SERIAL', SERIAL).strip() != SERIAL:
    raise RuntimeError('CLI 与本机组件的机器人身份不一致，请重新配置')
CURRENT_FIRMWARE = 'qy2502_1_v2d0-soc0-v1.0.1.0-R-202610141130'
FIRMWARE = 'qy2502_1_v2d0-soc0-v1.0.1.0-R-202610141130'
FIRMWARE_POLICY = "no_version_gate"
STATE = Path(SETTINGS['state_dir']).resolve()


def sanitize(value):
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    if isinstance(value, dict):
        return {key: sanitize(item) for key, item in value.items()
                if not any(word in key.lower() for word in ('password', 'token', 'secret', 'credential', 'private_key', 'passphrase'))
                and key.lower() not in ('pwd', 'psk')}
    return value


def rpc(service, payload=None):
    allowed = {'GetRobotState', 'GetMcAction', 'GetCurrentInputSource', 'GetNetworkState',
               'GetWifiState', 'GetRobotRuntimeModel', 'GetVolume', 'GetMute', 'PlayTts'}
    if service not in allowed:
        raise ValueError('此组件不支持该机器人服务')
    body = json.dumps({'service_name': '/aimdk_5Fmsgs/srv/' + service if service.startswith('Get') else service, 'service_type': service,
                       'data': json.dumps(payload if payload is not None else {})})
    from ssh_transport import connect, rpc_client
    client = rpc_client(connect())
    try:
        client.request('POST', '/rpc/interface.ProductionTesterSrv/Call', body.encode(),
                       {'Content-Type': 'application/json', 'Timeout': '5s'})
        response = client.getresponse()
        raw = response.read(1024 * 1024 + 1)
        if response.status != 200 or len(raw) > 1024 * 1024:
            raise RuntimeError('机器人 HTTP 回执异常')
        outer = json.loads(raw)
        if outer.get('code') != 1000:
            raise RuntimeError('机器人 RPC 拒绝请求，不自动重发')
        data = json.loads(outer['data']) if isinstance(outer.get('data'), str) else outer.get('data')
        if not isinstance(data, dict):
            raise RuntimeError('机器人回执格式异常')
        code = data.get('header', {}).get('code', data.get('header', {}).get('header', {}).get('code',
                    data.get('response', {}).get('header', {}).get('code', 0)))
        if code != 0:
            raise RuntimeError('机器人业务回执拒绝，不自动重发')
        return data
    finally:
        client.close()


def identity(check_firmware=True, refresh=False):
    from ssh_transport import connection_identity
    data = connection_identity(refresh=refresh)
    if data.get('series') != MODEL or data.get('sn') != SERIAL:
        raise RuntimeError('机器人型号或 SN 不匹配')
    # check_firmware is retained for caller compatibility; version is informational only.
    return {'host': HOST, 'serial': SERIAL, 'firmware': data.get('software_version')}


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + secrets.token_hex(8) + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8') as output:
            json.dump(value, output, ensure_ascii=False)
        if os.name != 'nt':
            temporary.chmod(0o600)
        for attempt in range(8):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(min(.02 * 2 ** attempt, .5))
    finally:
        temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def motion_submission_lock():
    """Share the CLI's exclusive submission lock across Q1/T1 launchers."""
    file = Path(SETTINGS.get('motion_lock_path', STATE / '.motion-lock')).resolve()
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = file.open('x', encoding='utf-8')
    except FileExistsError as error:
        raise RuntimeError('另一个机器人动作正在执行；先查询状态，勿并发下发动作') from error
    try:
        with handle:
            json.dump({'pid': os.getpid(), 'started': time.time()}, handle)
            handle.flush()
            yield
    finally:
        file.unlink(missing_ok=True)


@contextlib.contextmanager
def file_lock(name, timeout=5):
    STATE.mkdir(parents=True, exist_ok=True)
    file = STATE / (name + '.lock')
    # Kernel locks are released if the launcher crashes or the PC restarts.
    # Keep the lock inode instead of unlinking it while another waiter opens it.
    with file.open('a+b') as handle:
        if file.stat().st_size == 0:
            handle.write(b'0'); handle.flush()
        deadline = time.monotonic() + timeout
        while True:
            try:
                handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if time.monotonic() >= deadline:
                    raise RuntimeError('另一项本机操作正在执行：' + name) from error
                time.sleep(.05)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
