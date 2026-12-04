"""Authenticated local client and atomic detached Session Service discovery."""
import argparse
import contextlib
import csv
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import time

PROTOCOL = 1
ROOT = Path(__file__).resolve().parents[1]


def configuration():
    file = Path(os.environ.get('QIYUAN_SUITE_SETTINGS', ROOT / 'suite-settings.json')).resolve()
    raw = file.read_bytes()
    settings = json.loads(raw.decode('utf-8-sig'))
    profile = hashlib.sha256(str(file).encode()).hexdigest()[:24]
    directory = Path.home() / '.prime-cli/sessions' / profile
    digest = hashlib.sha256(raw + str(ROOT).encode())
    for name in ('profile.json', 'known_hosts'):
        auth = Path(settings['state_dir']) / 'credentials' / name
        digest.update(auth.read_bytes() if auth.exists() else b'')
    for name in ('session_client.py', 'session_service.py', 'session_agent.py', 'session_agent_bootstrap.py', 'session_channels.py', 'session_servo_remote.py', 'native_transform_remote.py', 't1_speech_resource_remote.py', 't1_motion_profile_remote.py', 'ssh_transport.py', 'suite_common.py'):
        digest.update((ROOT / 'components' / name).read_bytes())
    return file, settings, directory, digest.hexdigest()


def secure_directory(directory):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != 'nt':
        directory.chmod(0o700)
        return
    # Restrict inherited access before publishing a manifest containing a token.
    row = next(csv.reader(subprocess.check_output(['whoami', '/user', '/fo', 'csv', '/nh'], text=True).splitlines()))
    sid = row[-1].strip()
    if not sid.startswith('S-1-'):
        raise RuntimeError('Cannot resolve current Windows account SID')
    subprocess.run(['icacls', str(directory), '/inheritance:r', '/grant:r', '*' + sid + ':(OI)(CI)F'],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


@contextlib.contextmanager
def startup_lock(directory, timeout=125):
    secure_directory(directory)
    with (directory / 'startup.lock').open('a+b') as handle:
        if handle.tell() == 0:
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
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Session Service 启动锁超时')
                time.sleep(.05)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def request(meta, method, path, body=None, timeout=125):
    client = http.client.HTTPConnection('127.0.0.1', meta['port'], timeout=timeout)
    try:
        raw = None if body is None else json.dumps(body).encode()
        client.request(method, path, raw, {'X-Session-Token': meta['token'], 'X-Session-Instance': meta['instance_id'],
                                         'Content-Type': 'application/json'})
        response = client.getresponse()
        raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise RuntimeError('Session Service 回执过大')
        value = json.loads(raw)
        if response.status != 200:
            raise RuntimeError(value.get('error', 'Session Service 请求失败'))
        return value
    finally:
        client.close()


def discover(directory, fingerprint):
    try:
        meta = json.loads((directory / 'manifest.json').read_text())
        health = request(meta, 'GET', '/v1/health', timeout=1)
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        return None
    except RuntimeError:
        return None
    if health['fingerprint'] != fingerprint or health['protocol'] != PROTOCOL:
        # Never start a second owner while an old configuration is still live.
        raise RuntimeError('Session 配置或代码已变化，请先用原配置停止旧 session，再重新运行')
    return meta


def ensure(start=True):
    file, settings, directory, fingerprint = configuration()
    meta = discover(directory, fingerprint)
    if meta or not start:
        return meta
    if settings.get('transport') != 'ssh' or not settings.get('python_path'):
        raise RuntimeError('请运行 prime-cli setup 配置 SSH 和 Python')
    with startup_lock(directory):
        meta = discover(directory, fingerprint)
        if meta:
            return meta
        with (directory / 'service.log').open('ab') as log:
            options = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
            env = dict(os.environ, QIYUAN_SUITE_SETTINGS=str(file), PRIME_SESSION_OWNER='1')
            child = subprocess.Popen([settings['python_path'], '-B', '-X', 'utf8', str(ROOT / 'components/session_service.py')],
                                     env=env, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            meta = discover(directory, fingerprint)
            if meta:
                return meta
            if child.poll() is not None:
                raise RuntimeError('Session Service 启动失败，请查看 ' + str(directory / 'service.log'))
            time.sleep(.05)
        raise RuntimeError('Session Service 启动超时，请查看 ' + str(directory / 'service.log'))


def operation(action, input=None, request_id=None, timeout=120):
    import uuid
    meta = ensure()
    identifier = request_id or str(uuid.uuid4())
    try:
        value = request(meta, 'POST', '/v1/operations', {'request_id': identifier, 'action': action, 'input': input, 'timeout': timeout}, timeout + 5)
    except (OSError, http.client.HTTPException) as error:
        raise RuntimeError(f'Session 回执中断，结果可能未知；request_id={identifier}；不自动重发') from error
    if not value.get('ok'):
        raise RuntimeError(value.get('error', 'Session 操作失败') + '; request_id=' + identifier)
    return value['result']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('ensure', 'status', 'stop'))
    args = parser.parse_args()
    if args.action == 'ensure':
        print(json.dumps(ensure()))
    else:
        # status/stop can address an old instance even after settings/source updates.
        _, _, directory, _ = configuration()
        try:
            meta = json.loads((directory / 'manifest.json').read_text())
            value = request(meta, 'GET' if args.action == 'status' else 'POST', '/v1/session' if args.action == 'status' else '/v1/session/stop')
        except (FileNotFoundError, ConnectionRefusedError):
            value = {'running': False}
        print(json.dumps(value))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'ok': False, 'error': str(error)}))
        sys.exit(1)
