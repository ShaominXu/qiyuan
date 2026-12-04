"""Executed in RAM through authenticated SSH; never installs services or opens LAN ports."""
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import threading


def run(spec):
    from audio_capture_core import select_profile
    if not shutil.which('pactl') or not shutil.which('parec'):
        raise RuntimeError('机器人缺少 pactl 或 parec；未自动安装或修改音频服务')
    env = dict(os.environ)
    pulse = Path('/run/user/1000/pulse/native')
    if pulse.exists():
        env['PULSE_SERVER'] = 'unix:' + str(pulse)
    def command(args):
        result = subprocess.run(args, env=env, capture_output=True, timeout=8, check=True)
        return result.stdout.decode('utf-8')
    sources = json.loads(command(['pactl', '--format=json', 'list', 'sources']))
    default = command(['pactl', 'get-default-source']).strip()
    profile = select_profile(sources, default, spec['source'])
    if spec['action'] == 'check':
        print(json.dumps(dict(ok=True, profile=profile, capture_started=False)), flush=True)
        return
    if spec['action'] != 'stream':
        raise ValueError('Invalid capture action')
    child = subprocess.Popen(['parec', '--device=' + profile['device'], '--raw',
                              '--format=s16le', '--rate=48000',
                              '--channels=' + str(profile['channels']), '--latency-msec=40'],
                             env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
    def stop_on_disconnect():
        try:
            while os.read(sys.stdin.fileno(), 1024):
                pass
        finally:
            if child.poll() is None:
                child.terminate()
    threading.Thread(target=stop_on_disconnect, daemon=True).start()
    try:
        ready, _, _ = select.select([child.stdout], [], [], 8)
        if not ready:
            raise RuntimeError('机器人采集超时，没有启动音频流')
        first = os.read(child.stdout.fileno(), 8192)
        if not first:
            raise RuntimeError('parec 无法启动采集；未更改默认设备、音量或服务')
        print(json.dumps(dict(ok=True, profile=profile, capture_started=True)), flush=True)
        sys.stdout.buffer.write(first)
        sys.stdout.buffer.flush()
        while True:
            data = os.read(child.stdout.fileno(), 16384)
            if not data:
                break
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
    finally:
        if child.poll() is None:
            child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


if __name__ == '__main__':
    try:
        spec = json.loads(sys.stdin.buffer.readline(65537))
        run(spec)
    except Exception as error:
        print(json.dumps(dict(ok=False, error=str(error))), flush=True)
        sys.exit(1)
