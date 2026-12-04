"""WorkBuddy entry point. Merely installing this skill never starts speech."""
import argparse
import json
import math
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import http.client
from pathlib import Path

from core import AGE_GROUPS, APP_ID, ROOT, Vision, audio_status, camera_frame, load_greetings, read_http, welcome_variants
from video_start import ensure_video
from suite_common import HOST, SERIAL, SETTINGS, STATE, file_lock

PORT = int(SETTINGS.get('greeting_local_port', 8770))
RUNTIME = STATE / 'greeting'


def status():
    for attempt in range(2):
        try:
            # A monitor expiring during a read can reset its last HTTP connection.
            # Retry only this read; never replay a speech or stop request.
            raw, kind = read_http(f'http://127.0.0.1:{PORT}/status', timeout=5)
            break
        except urllib.error.URLError as error:
            if isinstance(error.reason, ConnectionRefusedError):
                return {'app_id': APP_ID, 'state': 'stopped', 'running': False}
            if not isinstance(error.reason, ConnectionResetError) or attempt:raise
        except (ConnectionResetError, http.client.RemoteDisconnected):
            if attempt:raise
        time.sleep(.15)
    value = json.loads(raw)
    if (kind != 'application/json' or value.get('app_id') != APP_ID
            or Path(value.get('skill_root', '')).resolve() != ROOT
            or value.get('robot_host') != HOST or value.get('serial') != SERIAL):
        raise ValueError('问候端口被其他程序或另一份技能占用；未更改其他程序')
    return {'running': value.get('state') not in {'stopped', 'error'}, **value}


def check():
    began = time.monotonic()
    jpeg, camera = camera_frame()
    audio = audio_status()
    vision = Vision()
    faces, orientation = vision.analyze(jpeg)
    return {'ok': True, 'mode': 'check', 'camera_online': camera['online'],
            'faces': len(faces), 'coarse_age_groups': [face['group'] for face in faces],
            'orientation_degrees': orientation, 'audio': audio,
            'elapsed_ms': round((time.monotonic() - began) * 1000, 1),
            'speech_requests_sent': 0, 'images_saved': 0}


def _start(dry_run=False, duration=0, quiet_start=False):
    load_greetings()
    existing = status()
    if existing['running']:
        if existing.get('dry_run') != dry_run:
            raise ValueError('已运行的问候进程模式不同；请先停止，再启动所需模式')
        video = ensure_video()
        return {'ok': True, 'already_running': True, 'video': video, **status()}
    video = ensure_video()
    # Preflight only reads the camera and robot; no speech during startup.
    camera_frame()
    audio_status()
    RUNTIME.mkdir(exist_ok=True, parents=True)
    run_id = secrets.token_hex(24)
    command = [sys.executable, '-X', 'utf8', str(ROOT / 'scripts' / 'monitor.py'), '--run-id', run_id]
    if quiet_start:
        command.append('--quiet-start')
    if dry_run:
        command.append('--dry-run')
    if duration:
        command.extend(['--duration', str(duration)])
    with (RUNTIME / 'monitor.log').open('ab') as log:
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
        child = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        value = status()
        if value.get('running') and value.get('run_id') != run_id:
            raise ValueError('问候服务实例变化，未重复启动')
        if value.get('state') == 'watching':
            return {'ok': True, 'video': video, **value}
        if value.get('state') in {'error', 'speech_paused'}:
            raise ValueError(value.get('error') or '启动失败')
        if child.poll() is not None:
            raise ValueError('问候进程已退出，请查看本机 greeting/monitor.log')
        time.sleep(.25)
    raise ValueError('启动状态未确认，请先运行 status；不要重复启动或改用手动播报')


def start(dry_run=False, duration=0, quiet_start=False):
    if not math.isfinite(duration) or duration < 0:
        raise ValueError('duration 必须是有限非负数')
    with file_lock('suite-greeting-control'):
        return _start(dry_run, duration, quiet_start)


def preview(group=None):
    config = load_greetings()
    groups = {}
    for key in [group] if group else AGE_GROUPS:
        variants = welcome_variants(key, config)
        # Show different combinations without consuming the monitor's history.
        step = max(1, len(variants) // 5)
        groups[key] = {'variant_count': len(variants), 'examples': variants[::step][:5]}
    return {'ok': True, 'mode': 'preview', 'greeting_mode': 'age_only',
            'phrase_mode': 'mixed_fragments', 'robot_name': config['robot_name'],
            'groups': groups, 'speech_requests_sent': 0}


def _stop():
    existing = status()
    if not existing['running']:
        return {'ok': True, 'state': 'stopped', 'already_stopped': True}
    session = json.loads((RUNTIME / 'session.json').read_text(encoding='utf-8'))
    if (not existing.get('run_id') or existing.get('run_id') != session.get('run_id')
            or session.get('robot_host') != HOST or session.get('serial') != SERIAL
            or session.get('skill_root') != str(ROOT) or session.get('port') != PORT):
        raise ValueError('问候实例身份不匹配，未停止其他进程')
    try:
        read_http(f'http://127.0.0.1:{PORT}/stop', b'{}',
                  {'X-Greeting-Token': session['token'], 'Content-Type': 'application/json'}, timeout=3)
    except (ConnectionResetError, http.client.RemoteDisconnected, urllib.error.URLError):
        if not status()['running']:
            return {'ok': True, 'state': 'stopped', 'stop_receipt_confirmed': False,
                    'queued_audio_may_finish': True}
        raise
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        value = status()
        if not value['running']:
            return {'ok': True, 'state': 'stopped', 'queued_audio_may_finish': True}
        time.sleep(.2)
    raise ValueError('已请求停止，进程仍在退出；请检查 status，勿重发语音')


def stop():
    with file_lock('suite-greeting-control'):
        return _stop()


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'stop', 'status', 'check', 'preview'])
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--duration', type=float, default=0)
    parser.add_argument('--age-group', choices=AGE_GROUPS)
    parser.add_argument('--quiet-start', action='store_true')
    options = parser.parse_args()
    if not math.isfinite(options.duration) or options.duration < 0 or ((options.dry_run or options.duration) and options.action != 'start'):
        parser.error('dry-run and duration are start options; duration must be nonnegative')
    if options.age_group and options.action != 'preview':
        parser.error('age-group is a preview option')
    if options.quiet_start and options.action != 'start':
        parser.error('quiet-start is a start option')
    try:
        result = {'start': lambda: start(options.dry_run, options.duration, options.quiet_start),
                  'stop': stop, 'status': status, 'check': check,
                  'preview': lambda: preview(options.age_group)}[options.action]()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False, indent=2))
        sys.exit(1)
