"""Invoke the persistent Q1 ESR manager through authenticated SSH."""

import base64
import json
import os
from pathlib import Path
import shlex
import sys
from threading import Thread

from ssh_transport import close, connect


def legacy_main():
    action = sys.argv[1]
    if action not in ('ensure', 'session', 'capture', 'cleanup'):
        raise ValueError('Unknown Q1 ESR operation.')
    seconds = int(sys.argv[2]) if action in ('capture', 'session') else 0
    if action in ('capture', 'session') and not 1 <= seconds <= 60:
        raise ValueError('Capture duration must be between 1 and 60 seconds.')
    components = Path(__file__).resolve().parent
    source = (components / 'q1_esr_manager.py').read_text(encoding='utf-8')
    limit = seconds + (155 if action == 'session' else 40)
    command = (
        'source /opt/ros/humble/setup.bash >/dev/null && '
        'source /robot/software/interface/setup.bash >/dev/null && '
        'ulimit -c 0 && '
        f'exec timeout -k 3s {limit}s /usr/bin/python3 -B -u -c '
        f'{shlex.quote(source)} {action} {seconds}'
    )
    ssh = connect()
    stdin, stdout, _ = ssh.exec_command('bash -c ' + shlex.quote(command), timeout=limit + 5)
    stdout.channel.set_combine_stderr(True)
    if action in ('ensure', 'session'):
        files = {
            'q1_esr_service.py': components / 'q1_esr_service.py',
            'q1_esr_stream_probe.py': components.parent / 'examples/q1_esr_stream_probe.py',
        }
        sources = {name: base64.b64encode(path.read_bytes()).decode() for name, path in files.items()}
        stdin.write(json.dumps(sources) + '\n')
        stdin.flush()
    if action == 'session':
        def relay_start():
            try:
                if os.read(0, 32) == b'start\n':
                    stdin.write('start\n')
                    stdin.flush()
            finally:
                stdin.channel.shutdown_write()

        Thread(target=relay_start, daemon=True).start()
        ready = stdout.readline(1024 * 1024)
        try:
            ready_result = json.loads(ready)
        except ValueError:
            details = (ready + stdout.read(2048).decode(errors='replace')).strip().splitlines()
            raise RuntimeError(details[-1] if details else 'Q1 ESR 节点未就绪。') from None
        if ready_result.get('ready') is not True:
            raise RuntimeError('Q1 ESR 节点未就绪。')
        sys.stdout.write(ready)
        sys.stdout.flush()
    else:
        stdin.channel.shutdown_write()
    output = stdout.read(1024 * 1024 + 1)
    if len(output) > 1024 * 1024:
        raise RuntimeError('Q1 ESR 回执过大。')
    if stdout.channel.recv_exit_status() != 0:
        lines = output.decode(errors='replace').strip().splitlines()
        raise RuntimeError(lines[-1] if lines else 'Q1 ESR 未返回结果。')
    sys.stdout.buffer.write(output)


def main():
    if os.environ.get('PRIME_SESSION_MODE') == 'legacy':
        return legacy_main()
    from session_client import operation
    action = sys.argv[1]
    if action == 'cleanup':
        print(json.dumps(operation('esr_cleanup')))
        return
    if action not in ('ensure', 'session', 'capture'):
        raise ValueError('Unknown ESR operation')
    seconds = int(sys.argv[2]) if action in ('capture', 'session') else 0
    if action in ('capture', 'session') and not 1 <= seconds <= 60:
        raise ValueError('Invalid capture duration')
    if action in ('ensure', 'session'):
        ready = operation('esr_prepare')
        print(json.dumps(ready), flush=True)
        if action == 'ensure' or sys.stdin.buffer.readline() != b'start\n':
            return
    print(json.dumps(operation('esr_capture', {'seconds': seconds}), ensure_ascii=False), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
    finally:
        close()
