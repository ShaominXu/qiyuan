"""Inspect Q1 original resources over the already authenticated SSH session."""
import json
import shlex
from pathlib import Path


def inspect(ssh, variant='A'):
    if variant not in ('A', 'B', 'C'):
        raise ValueError('仅支持原厂讲话动作 A/B/C')
    code = Path(__file__).with_name('q1_speech_resource_remote.py').read_text(encoding='utf-8')
    stdin, stdout, stderr = ssh.exec_command(
        'timeout 10s /usr/bin/python3 -B -c ' + shlex.quote(code), timeout=15)
    stdin.write(json.dumps({'variant': variant}))
    stdin.flush()
    stdin.channel.shutdown_write()
    raw = stdout.read(8193)
    if len(raw) > 8192 or stdout.channel.recv_exit_status() != 0:
        raise RuntimeError('原厂讲话资源查询失败')
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get('writes_sent') != 0:
        raise RuntimeError('原厂讲话资源查询回执异常')
    return result
