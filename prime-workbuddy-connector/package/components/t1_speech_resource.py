"""Legacy resource inspection over an existing authenticated SSH connection."""
import json
from pathlib import Path
import shlex


def inspect(ssh, motion_id=2024):
    code = Path(__file__).with_name('t1_speech_resource_remote.py').read_text(encoding='utf-8')
    stdin, stdout, stderr = ssh.exec_command(
        'timeout 10s /usr/bin/python3 -B -c ' + shlex.quote(code), timeout=15)
    stdin.write(json.dumps({'motion_id': motion_id}) + '\n')
    stdin.channel.shutdown_write()
    raw = stdout.read(8193)
    if len(raw) > 8192 or stdout.channel.recv_exit_status() != 0:
        raise RuntimeError('T1 原厂上肢资源查询失败')
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get('writes_sent') != 0:
        raise RuntimeError('T1 原厂上肢资源查询回执异常')
    return result
