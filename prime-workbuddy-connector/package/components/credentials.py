"""Per-computer SSH authentication with first-use pinning after identity verification."""
import argparse
import base64
import contextlib
import ctypes
import getpass
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import time

from suite_common import HOST, SERIAL, MODEL, STATE, ROOT, SETTINGS, identity, atomic_json

DIRECTORY = STATE / 'credentials'
METADATA = DIRECTORY / 'profile.json'
KNOWN_HOSTS = DIRECTORY / 'known_hosts'
KEYCHAIN_SERVICE = 'WorkBuddyRobotSuite'
CONNECT_TIMEOUT_SECONDS = 120


def ssh_port(value):
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise ValueError('SSH 端口必须为 1～65535 的整数。') from None
    if isinstance(value, bool) or str(value).strip() != str(port) or not 1 <= port <= 65535:
        raise ValueError('SSH 端口必须为 1～65535 的整数。')
    return port


def key_path(value):
    """Interpret an identity filename, never a shell command or key contents."""
    value = str(value)
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError('请填写 SSH -i 后面的本机私钥路径。')
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('\"', "'"):
        value = value[1:-1].strip()
    if not value:
        raise ValueError('请填写 SSH -i 后面的本机私钥路径。')
    path = Path(value).expanduser()
    if str(path).startswith(('\\\\', '//')) or value.startswith(('\\\\', '//')):
        raise ValueError('SSH 私钥必须位于本机，不能使用网络共享路径。')
    if not path.is_absolute():
        raise ValueError('请选择本机已有 SSH 私钥的绝对路径。')
    if path.suffix.lower() == '.pub':
        raise ValueError('请选择私钥文件，不能选择 .pub 公钥文件。')
    resolved = path.resolve()
    if str(resolved).startswith(('\\\\', '//')):
        raise ValueError('SSH 私钥必须位于本机，不能使用网络共享路径。')
    if resolved.suffix.lower() == '.pub':
        raise ValueError('请选择私钥文件，不能选择 .pub 公钥文件。')
    if not resolved.is_file():
        raise ValueError('请选择本机已有 SSH 私钥的绝对路径。')
    return str(resolved)


def settings_selection():
    """A non-secret settings snapshot keeps deliberate CLI overrides usable."""
    return {name: SETTINGS.get(name) for name in
            ('robot_ssh_key_file', 'robot_ssh_username', 'robot_ssh_port') if name in SETTINGS}


def host_key_name(port=22, host=HOST):
    return host if port == 22 else '[' + host + ']:' + str(port)


@contextlib.contextmanager
def file_lock(name, timeout=30):
    directory = STATE / 'locks'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (name + '.lock')
    with path.open('a+b') as handle:
        if path.stat().st_size == 0:
            handle.write(b'0'); handle.flush()
        deadline = time.monotonic() + timeout
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    handle.seek(0); msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError('另一项同类操作仍在执行，请稍后重试。')
                time.sleep(.05)
        try:
            yield
        finally:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0); msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def seal(data, decrypt=False):
    """Windows DPAPI; existing encrypted bytes are not portable to another account."""
    if os.name != 'nt':
        raise RuntimeError('DPAPI 仅适用于 Windows 当前用户。')
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_byte))]
    raw = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(raw, ctypes.POINTER(ctypes.c_byte)))
    output = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel.LocalFree(ctypes.cast(output.data, ctypes.c_void_p))


def keychain(account, password=None):
    """Use macOS Security.framework directly; password never appears in argv."""
    if sys.platform != 'darwin':
        raise RuntimeError('此凭据需要在原 Mac 的钥匙串中读取。')
    security = ctypes.CDLL('/System/Library/Frameworks/Security.framework/Security')
    core = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    pointer = ctypes.c_void_p
    security.SecKeychainFindGenericPassword.argtypes = [pointer, ctypes.c_uint32, pointer,
        ctypes.c_uint32, pointer, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(pointer), ctypes.POINTER(pointer)]
    security.SecKeychainFindGenericPassword.restype = ctypes.c_int32
    security.SecKeychainAddGenericPassword.argtypes = [pointer, ctypes.c_uint32, pointer,
        ctypes.c_uint32, pointer, ctypes.c_uint32, pointer, ctypes.POINTER(pointer)]
    security.SecKeychainAddGenericPassword.restype = ctypes.c_int32
    security.SecKeychainItemModifyAttributesAndData.argtypes = [pointer, pointer, ctypes.c_uint32, pointer]
    security.SecKeychainItemModifyAttributesAndData.restype = ctypes.c_int32
    security.SecKeychainItemFreeContent.argtypes = [pointer, pointer]
    core.CFRelease.argtypes = [pointer]
    service = KEYCHAIN_SERVICE.encode('utf-8'); user = account.encode('utf-8')
    length = ctypes.c_uint32(); data = pointer(); item = pointer()
    result = security.SecKeychainFindGenericPassword(None, len(service), service, len(user), user,
        ctypes.byref(length), ctypes.byref(data), ctypes.byref(item))
    try:
        if password is None:
            if result != 0:
                raise RuntimeError('Mac 钥匙串凭据不可用，状态码 ' + str(result) + '，请重新认证。')
            return ctypes.string_at(data, length.value).decode('utf-8')
        raw = password.encode('utf-8')
        if result == 0:
            changed = security.SecKeychainItemModifyAttributesAndData(item, None, len(raw), raw)
        elif result == -25300:
            changed = security.SecKeychainAddGenericPassword(None, len(service), service, len(user), user,
                len(raw), raw, None)
        else:
            raise RuntimeError('无法打开 Mac 钥匙串，状态码 ' + str(result))
        if changed != 0:
            raise RuntimeError('Mac 钥匙串保存失败，状态码 ' + str(changed))
    finally:
        if data.value:
            security.SecKeychainItemFreeContent(None, data)
        if item.value:
            core.CFRelease(item)


def load_profile():
    try:
        value = json.loads(METADATA.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    if not isinstance(value, dict) or value.get('serial') != SERIAL or value.get('host') != HOST or value.get('model', MODEL) != MODEL:
        raise RuntimeError('已保存的 SSH 认证目标与当前 IP、SN 不一致，请在终端重新认证。')
    if value.get('auth') not in ('password', 'key') or not value.get('username'):
        raise RuntimeError('SSH 认证配置不完整，请在终端重新认证。')
    ssh_port(value.get('port', 22))
    requested = settings_selection()
    if 'settings_selection' in value:
        stale = value['settings_selection'] != requested
    else:
        stale = ('robot_ssh_username' in requested and requested['robot_ssh_username'] != value['username'])
        stale = stale or ('robot_ssh_port' in requested and ssh_port(requested['robot_ssh_port']) != value.get('port', 22))
        configured_key = requested.get('robot_ssh_key_file')
        if configured_key:
            stale = stale or value['auth'] != 'key' or key_path(configured_key) != value.get('key_file')
    if stale:
        raise RuntimeError('SSH 私钥、用户名或端口设置已变化，请重新运行 prime-cli auth 完成认证。')
    if value['auth'] == 'password' and (value.get('password_store') not in ('dpapi', 'keychain')
            or not value.get('password_dpapi' if value.get('password_store') == 'dpapi' else 'password_account')):
        raise RuntimeError('已保存的安全登录凭据不完整，请重新认证。')
    return value


def status():
    try:
        profile = load_profile()
        pinned = bool(profile and profile_fingerprint(known_host_keys(), profile))
        ready = pinned
        if profile and profile.get('auth') == 'password':
            ready = ready and (profile.get('password_store') == ('dpapi' if os.name == 'nt' else 'keychain' if sys.platform == 'darwin' else None))
        if profile and profile.get('auth') == 'key':
            ready = ready and Path(profile.get('key_file', '')).is_file()
            for field in ('password', 'passphrase'):
                if profile.get(field + '_store'):
                    ready = ready and profile[field + '_store'] == ('dpapi' if os.name == 'nt' else 'keychain' if sys.platform == 'darwin' else None)
        return {'configured': ready, 'needs_auth': not ready,
                'authentication': profile.get('auth') if profile else None,
                'host_key_pinned': pinned}
    except (OSError, ValueError, RuntimeError) as error:
        return {'configured': False, 'needs_auth': True, 'error': str(error)}


def secret(profile, field='password'):
    storage = profile.get(field + '_store')
    if storage == 'dpapi':
        return seal(base64.b64decode(profile[field + '_dpapi']), decrypt=True).decode('utf-8')
    if storage == 'keychain':
        return keychain(profile[field + '_account'])
    raise RuntimeError('没有可用的安全凭据，请在本机终端重新认证。')


def save_secret(profile, value, field='password'):
    if os.name == 'nt':
        profile[field + '_store'] = 'dpapi'
        profile[field + '_dpapi'] = base64.b64encode(seal(value.encode('utf-8'))).decode('ascii')
    elif sys.platform == 'darwin':
        account = SERIAL + ':' + profile['username'] + ':' + field
        keychain(account, value)
        profile[field + '_store'] = 'keychain'
        profile[field + '_account'] = account
    else:
        raise RuntimeError('密码持久保存仅支持 Windows DPAPI 或 Mac 钥匙串；可改用 SSH 私钥。')


def fingerprint(key):
    return 'SHA256:' + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode('ascii').rstrip('=')


def discover_host_key(port=22):
    import paramiko
    with socket.create_connection((HOST, port), timeout=CONNECT_TIMEOUT_SECONDS) as sock:
        transport = paramiko.Transport(sock)
        try:
            transport.start_client(timeout=CONNECT_TIMEOUT_SECONDS)
            return transport.get_remote_server_key()
        finally:
            transport.close()


def known_host_keys():
    import paramiko
    keys = paramiko.HostKeys()
    if KNOWN_HOSTS.is_file():
        keys.load(str(KNOWN_HOSTS))
    return keys


def profile_fingerprint(keys, profile):
    expected = profile.get('host_key_sha256')
    old_keys = keys.lookup(host_key_name(ssh_port(profile.get('port', 22)), profile['host']))
    if old_keys and any(fingerprint(key) == expected for key in old_keys.values()):
        return expected
    return None


def verify_host_key(keys, expected_fingerprint, port):
    key = discover_host_key(port)
    hostname = host_key_name(port)
    current = fingerprint(key)
    if keys.lookup(hostname):
        if not keys.check(hostname, key):
            raise RuntimeError('SSH 主机公钥发生变化，未覆盖或连接。请核对真实设备。')
        if expected_fingerprint is not None and expected_fingerprint != current:
            raise RuntimeError('新地址的 SSH 主机指纹与已认证机器人不一致。')
        return key
    if expected_fingerprint is not None and expected_fingerprint != current:
        raise RuntimeError('SSH 主机指纹未通过核对，未保存或登录。')
    # An unknown key is used only for this login. Persist it after the private
    # key authenticates and verify_identity confirms the configured model/SN.
    return key


def save_host_key(keys, port, key):
    hostname = host_key_name(port)
    if keys.check(hostname, key):
        return
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    keys.add(hostname, key.get_name(), key)
    temporary = KNOWN_HOSTS.with_suffix('.tmp')
    keys.save(str(temporary)); os.chmod(temporary, 0o600); os.replace(temporary, KNOWN_HOSTS)


def _connect(profile, password=None, passphrase=None, host_key=None):
    import paramiko
    ssh = paramiko.SSHClient()
    if host_key is None:
        ssh.load_host_keys(str(KNOWN_HOSTS))
    else:
        hostname = host_key_name(ssh_port(profile.get('port', 22)))
        ssh.get_host_keys().add(hostname, host_key.get_name(), host_key)
    ssh.set_missing_host_key_policy(paramiko.RejectPolicy())
    options = dict(username=profile['username'], port=ssh_port(profile.get('port', 22)), timeout=CONNECT_TIMEOUT_SECONDS, auth_timeout=CONNECT_TIMEOUT_SECONDS,
                   banner_timeout=CONNECT_TIMEOUT_SECONDS, allow_agent=False, look_for_keys=False)
    if profile['auth'] == 'key':
        options['key_filename'] = profile['key_file']
        if passphrase is None and profile.get('passphrase_store'):
            passphrase = secret(profile, 'passphrase')
        if password is None and profile.get('password_store'):
            password = secret(profile)
        options['password'] = password or None
        options['passphrase'] = passphrase or password or None
    else:
        options['password'] = password if password is not None else secret(profile)
    try:
        ssh.connect(HOST, **options)
        return ssh
    except Exception:
        ssh.close(); raise


def setup(password=None, key_file=None, username='run', passphrase=None,
          expected_fingerprint=None, interactive=True, port=22, automatic=False):
    if not isinstance(username, str) or not username or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in username):
        raise ValueError('SSH 用户名无效。')
    port = ssh_port(port)
    if key_file is not None:
        key_file = key_path(key_file)
    if password is None and interactive:
        password = getpass.getpass('密钥口令（无口令直接回车）：')
    if not key_file:
        raise ValueError('请填写密钥路径')
    with file_lock('credentials'):
        keys = known_host_keys()
        if automatic:
            existing = status()
            if existing['configured'] and expected_fingerprint is None:
                return {**existing, 'reused': True}
        try:
            previous = json.loads(METADATA.read_text(encoding='utf-8'))
        except FileNotFoundError:
            previous = None
        if previous is not None:
            if (not isinstance(previous, dict) or previous.get('serial') != SERIAL
                    or previous.get('model', MODEL) != MODEL or not isinstance(previous.get('host'), str)):
                raise RuntimeError('已保存的 SSH 认证身份与当前型号、SN 不一致，请核对配置。')
            pinned_fingerprint = profile_fingerprint(keys, previous)
            if not pinned_fingerprint:
                raise RuntimeError('已保存的 SSH 主机指纹记录不完整，请核对认证记录。')
            if expected_fingerprint is not None and expected_fingerprint != pinned_fingerprint:
                raise RuntimeError('指定的 SSH 主机指纹与已认证机器人不一致。')
            expected_fingerprint = pinned_fingerprint
        key = verify_host_key(keys, expected_fingerprint, port)
        profile = {'host': HOST, 'serial': SERIAL, 'model': MODEL, 'username': username,
                   'port': port, 'host_key_sha256': fingerprint(key), 'auth': 'key',
                   'key_file': key_file, 'settings_selection': settings_selection()}
        if previous and previous.get('auth') == 'key' and previous.get('username') == username and previous.get('key_file') == key_file:
            for field in ('password', 'passphrase'):
                for suffix in ('store', 'account', 'dpapi'):
                    name = field + '_' + suffix
                    if name in previous:
                        profile[name] = previous[name]
        ssh = _connect(profile, password=password, passphrase=passphrase, host_key=key)
        try:
            from ssh_transport import verify_identity
            verify_identity(ssh)
        finally:
            ssh.close()
        if password:
            save_secret(profile, password)
        if passphrase:
            save_secret(profile, passphrase, field='passphrase')
        save_host_key(keys, port, key)
        atomic_json(METADATA, profile)
        try:
            os.chmod(METADATA, 0o600)
        except OSError:
            pass
        return {'ok': True, 'configured': True, 'host': HOST, 'serial': SERIAL,
                'authentication': profile['auth'], 'host_key_pinned': True,
                'host_key_sha256': profile['host_key_sha256'],
                'robot_files_modified': False}


@contextlib.contextmanager
def connection():
    # connect() authenticates and verifies every new owner transport. Borrowers
    # must neither query the same identity again nor close the shared owner.
    from ssh_transport import connect
    ssh = connect()
    yield ssh


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('setup', 'status', 'auto'))
    parser.add_argument('--service-dir')
    authentication = parser.add_mutually_exclusive_group()
    authentication.add_argument('-i', '--key-file')
    authentication.add_argument('--password', action='store_true', help='忽略已保存的私钥路径，改用密码认证')
    parser.add_argument('--username')
    parser.add_argument('--port')
    parser.add_argument('--separate-passphrase', action='store_true', help='隐藏输入独立私钥口令')
    parser.add_argument('--password-stdin', action='store_true')
    parser.add_argument('--host-key-sha256')
    args = parser.parse_args()
    if args.service_dir and Path(args.service_dir).resolve() != ROOT.resolve():
        raise ValueError('认证入口与服务目录不一致。')
    if args.action == 'status':
        result = status()
    else:
        if args.password:raise ValueError('本包要求 SSH 私钥，不支持 --password 登录模式')
        password = sys.stdin.readline().rstrip('\r\n') if args.password_stdin else None
        interactive = args.action != 'auto' and not args.password_stdin and sys.stdin.isatty()
        key_file = args.key_file or SETTINGS.get('robot_ssh_key_file')
        if not key_file and interactive:
            key_file = input('密钥路径：').strip()
        key_file = key_path(key_file)
        username = args.username or str(SETTINGS.get('robot_ssh_username', 'run'))
        port = args.port or SETTINGS.get('robot_ssh_port', 22)
        if args.separate_passphrase and not interactive:raise ValueError('独立私钥口令需交互终端输入')
        passphrase = getpass.getpass('私钥解锁口令：') if args.separate_passphrase else None
        result = setup(password=password, passphrase=passphrase, key_file=key_file, username=username, port=port,
            expected_fingerprint=args.host_key_sha256, interactive=interactive, automatic=args.action == 'auto')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'ok': False, 'error': str(error), 'automatic_retry': False}, ensure_ascii=False))
        sys.exit(1)
