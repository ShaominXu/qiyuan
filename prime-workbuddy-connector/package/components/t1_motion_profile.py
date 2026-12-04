"""Inspect active transition rules over a verified existing SSH transport."""
import json
from pathlib import Path
import shlex


def inspect(ssh):
    source = Path(__file__).with_name('t1_motion_profile_remote.py').read_text(encoding='utf-8')
    stdin, stdout, stderr = ssh.exec_command(
        'timeout 10s /usr/bin/python3 -B -c ' + shlex.quote(source), timeout=15)
    stdin.channel.shutdown_write()
    raw = stdout.read(65537)
    if len(raw) > 65536 or stdout.channel.recv_exit_status() != 0:
        raise RuntimeError('T1 活动动作规则查询失败')
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get('writes_sent') != 0:
        raise RuntimeError('T1 活动动作规则回执异常')
    return result
