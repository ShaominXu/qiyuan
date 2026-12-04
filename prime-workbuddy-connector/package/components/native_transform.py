"""Authenticated finite native transform client; no remote files, no retries."""
import json
import shlex
import sys
import uuid
import time
from pathlib import Path

from suite_common import MODEL

if MODEL != 'T1':
    raise RuntimeError('此工具仅支持 T1')
from ssh_transport import connection_identity, connect


def validate_request(value):
    if not isinstance(value, dict) or value.get('operation') not in ('check', 'run'):
        raise ValueError('Invalid native transform operation')
    if value.get('target') not in ('biped', 'quadruped'):
        raise ValueError('Invalid native transform target')
    return {k:value[k] for k in ('operation', 'target')}


def execute(value, ssh=None):
    started = time.monotonic()
    spec = validate_request(value)
    owns_session = ssh is None
    if owns_session:
        ssh = connect()
    connected = time.monotonic()
    robot = connection_identity(ssh)
    verified = time.monotonic()
    spec.update(serial=robot['sn'], robot_identity=robot, request_id=uuid.uuid4().hex[:16])
    code = Path(__file__).with_name('native_transform_remote.py').read_text(encoding='utf-8')
    command = ('source /opt/ros/humble/setup.bash >/dev/null && '
               'source /robot/software/interface/setup.bash >/dev/null && '
               'exec timeout 90s /usr/bin/python3 -B -u -c ' + shlex.quote(code)
               + ' ' + shlex.quote(json.dumps(spec)))
    stdin, stdout, stderr = ssh.exec_command('bash -c ' + shlex.quote(command), timeout=100)
    stdin.channel.shutdown_write()
    receipt = None
    size = 0
    for line in stdout:
        size += len(line)
        if size > 65536:
            raise RuntimeError('Native transform receipt too large; do not replay')
        try:
            data = json.loads(line)
            if isinstance(data, dict) and 'ok' in data:
                receipt = data
        except ValueError:
            pass
    code = stdout.channel.recv_exit_status()
    if receipt is None or code != 0:
        raise RuntimeError('Native transform result unknown; do not replay')
    receipt['transport_timing_ms']={'ssh_connect':round((connected-started)*1000) if owns_session else 0,
                                   'ssh_session_reused':not owns_session,
                                   'identity_check':round((verified-connected)*1000),
                                   'remote_process':round((time.monotonic()-verified)*1000)}
    return receipt


if __name__ == '__main__':
    try:
        output = execute(json.loads(sys.stdin.readline(8193)))
    except Exception as error:
        output = {'ok': False, 'completed': False, 'error': str(error), 'automatic_retry': False}
    print(json.dumps(output, ensure_ascii=False))
    sys.exit(0 if output.get('ok') else 1)
