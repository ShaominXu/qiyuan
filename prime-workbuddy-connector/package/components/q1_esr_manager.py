"""Manage the CLI-owned Q1 ESR process on the robot."""

import base64
import fcntl
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

ROOT = Path.home() / '.prime-cli'
SERVICE = ROOT / 'q1-esr'
SOCKET = SERVICE / 'service.sock'
OWNER = SERVICE / '.prime-cli-owned'


def request(action, timeout=2, **parameters):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(timeout)
        client.connect(str(SOCKET))
        client.sendall((json.dumps({'action': action, **parameters}) + '\n').encode())
        with client.makefile('rb') as response:
            line = response.readline(1024 * 1024 + 1)
            if len(line) > 1024 * 1024:
                raise RuntimeError('Q1 ESR response exceeded the limit.')
    return json.loads(line)


def ensure(sources):
    installed = not SERVICE.exists()
    if installed:
        SERVICE.mkdir(mode=0o700)
        OWNER.touch(mode=0o600, exist_ok=False)
    try:
        request('status')
        return {'installed': False, 'ready': True}
    except (FileNotFoundError, ConnectionRefusedError):
        pass
    SOCKET.unlink(missing_ok=True)
    for filename, encoded in sources.items():
        if filename not in ('q1_esr_service.py', 'q1_esr_stream_probe.py'):
            raise ValueError('Invalid source filename.')
        target = SERVICE / filename
        temporary = target.with_suffix('.tmp')
        temporary.write_bytes(base64.b64decode(encoded, validate=True))
        temporary.replace(target)
    base = Path('/robot/software/aimrt_agent')
    env = dict(os.environ, LD_LIBRARY_PATH=':'.join(map(str, (
        base / 'lib', base / 'third_party/iflytek_esr/resource/engine/asr/bin',
        base / 'bin/iflytek_esr_demo/third_party/iflytek_esr/resource/engine/asr/bin',
        os.environ.get('LD_LIBRARY_PATH', ''),
    ))).rstrip(':'))
    process = subprocess.Popen(
        [sys.executable, '-B', '-u', str(SERVICE / 'q1_esr_service.py')],
        cwd=SERVICE, env=env, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline and process.poll() is None:
            try:
                request('status')
                return {'installed': installed, 'ready': True}
            except (FileNotFoundError, ConnectionRefusedError):
                time.sleep(0.1)
        raise RuntimeError('Q1 ESR 节点启动失败，请检查固件的 ESR 版本和设备授权。')
    except BaseException:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if installed:
            shutil.rmtree(SERVICE, ignore_errors=True)
        raise


def main():
    ROOT.mkdir(mode=0o700, exist_ok=True)
    with (ROOT / 'q1-esr.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        action = sys.argv[1]
        if SERVICE.is_symlink() or (SERVICE.exists() and not OWNER.is_file()):
            raise RuntimeError('Q1 ESR directory is not owned by Prime CLI.')
        if action in ('ensure', 'session'):
            result = ensure(json.loads(sys.stdin.readline(128 * 1024)))
            if action == 'session':
                seconds = int(sys.argv[2])
                if not 1 <= seconds <= 60:
                    raise ValueError('Capture duration must be between 1 and 60 seconds.')
                print(json.dumps(result), flush=True)
                if sys.stdin.readline(32).strip() != 'start':
                    return
                result = request('capture', timeout=seconds + 12, seconds=seconds)
        elif action == 'capture':
            seconds = int(sys.argv[2])
            result = request('capture', timeout=seconds + 12, seconds=seconds)
        elif action == 'cleanup':
            try:
                request('stop')
            except (FileNotFoundError, ConnectionRefusedError):
                SOCKET.unlink(missing_ok=True)
            deadline = time.monotonic() + 8
            while SOCKET.exists():
                if time.monotonic() >= deadline:
                    raise RuntimeError('Q1 ESR 节点退出超时。')
                time.sleep(0.1)
            removed = SERVICE.exists()
            if removed:
                shutil.rmtree(SERVICE)
            result = {'removed': removed}
        else:
            raise ValueError('Unknown Q1 ESR operation.')
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
