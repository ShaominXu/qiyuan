"""Explicitly started, local-only background monitor. No robot filesystem access."""
import argparse
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from core import APP_ID, HOST, ROOT, SERIAL, GreetingGate, SpeechUnconfirmed, Vision, WelcomePicker, camera_frame, greeting_text, load_greetings, send_greeting
from suite_common import SETTINGS, STATE, atomic_json

PORT = int(SETTINGS.get('greeting_local_port', 8770))


class Monitor:
    def __init__(self, dry_run, duration, quiet_start=False, run_id=''):
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.duration = duration
        self.dry_run = dry_run
        self.picker = WelcomePicker(None if dry_run else STATE / 'greeting' / 'welcome-variety.json')
        self.quiet_start = quiet_start
        self.state = {'app_id': APP_ID, 'skill_root': str(ROOT), 'robot_host': HOST, 'serial': SERIAL,
                      'run_id': run_id,
                      'state': 'loading', 'dry_run': dry_run, 'faces': 0, 'samples': 0,
                      'greetings_accepted': 0, 'dry_run_triggers': 0, 'speech_uncertain': False,
                      'last_greeting': None, 'error': '', 'sample_interval_seconds': 1,
                      'cooldown_seconds': 30, 'images_saved': 0, 'started_at': self.timestamp()}
        self.state.update(skill_version='2.0.0', greeting_mode='age_only',
                          phrase_mode='mixed_fragments', quiet_start=quiet_start)

    @staticmethod
    def timestamp():
        return datetime.now(timezone.utc).isoformat()

    def change(self, **fields):
        with self.lock:
            self.state.update(fields)

    def status(self):
        with self.lock:
            return dict(self.state)

    def work(self):
        deadline = time.monotonic() + self.duration if self.duration else float('inf')
        gate = GreetingGate()
        if self.quiet_start:
            gate.claim(time.monotonic())
        sequence, speech_failed = -1, False
        try:
            load_greetings()
            vision = Vision()
            self.change(state='watching')
            while not self.stop.is_set() and time.monotonic() < deadline:
                began = time.monotonic()
                try:
                    jpeg, camera = camera_frame()
                    if camera['frames'] <= sequence:
                        raise ValueError('等待更新的视频帧')
                    sequence = camera['frames']
                    faces, orientation = vision.analyze(jpeg, age_enabled=not gate.greeted and not speech_failed)
                    now = time.monotonic()
                    group = gate.update(faces, now)
                    state = 'speech_paused' if speech_failed else 'watching'
                    self.change(state=state, faces=len(faces), samples=self.status()['samples'] + 1,
                                orientation_degrees=orientation, last_sample_at=self.timestamp(),
                                processing_ms=round((now - began) * 1000, 1),
                                error=self.status()['error'] if speech_failed else '')
                    if group is not None and not speech_failed and not self.stop.is_set():
                        gate.claim(now)
                        if self.dry_run:
                            self.change(dry_run_triggers=self.status()['dry_run_triggers'] + 1,
                                        last_greeting={'group': group,
                                                       'text': greeting_text(group, self.picker),
                                                       'outcome': 'dry_run', 'at': self.timestamp()})
                        else:
                            result = send_greeting(group, self.stop, picker=self.picker)
                            self.change(last_greeting={'group': group, **result, 'at': self.timestamp()},
                                        greetings_accepted=self.status()['greetings_accepted'] + int(result['outcome'] == 'accepted'))
                except SpeechUnconfirmed as error:
                    speech_failed = True
                    self.change(state='speech_paused', speech_uncertain=True, error=str(error))
                except Exception as error:
                    gate.interrupt()
                    # A service restart may reset sequence. Never use cached frames.
                    sequence = -1
                    self.change(state='waiting_video' if not speech_failed else 'speech_paused',
                                faces=0, error=str(error))
                self.stop.wait(max(.05, 1 - (time.monotonic() - began)))
        except Exception as error:
            self.change(state='error', error=str(error))
        finally:
            self.stop.set()
            self.change(state='stopped' if self.status()['state'] != 'error' else 'error',
                        stopped_at=self.timestamp())


def serve(dry_run=False, duration=0, quiet_start=False, run_id=''):
    monitor = Monitor(dry_run, duration, quiet_start, run_id)
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, code, value):
            body = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            return self.headers.get('Host', '') in {f'127.0.0.1:{PORT}', f'localhost:{PORT}'}

        def do_GET(self):
            if not self.local():
                return self.respond(403, {'error': 'Local access only'})
            if self.path == '/status':
                return self.respond(200, monitor.status())
            self.respond(404, {'error': 'Unknown endpoint'})

        def do_POST(self):
            if not self.local() or not secrets.compare_digest(self.headers.get('X-Greeting-Token', ''), token):
                return self.respond(403, {'error': 'Local token required'})
            if self.path != '/stop':
                return self.respond(404, {'error': 'Unknown endpoint'})
            monitor.stop.set()
            monitor.change(state='stopping')
            self.respond(200, {'ok': True, 'state': 'stopping'})

    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    server.timeout = .25
    runtime = STATE / 'greeting'
    runtime.mkdir(exist_ok=True, parents=True)
    session = runtime / 'session.json'
    atomic_json(session, {'token': token, 'port': PORT, 'run_id': run_id,
                         'skill_root': str(ROOT), 'robot_host': HOST, 'serial': SERIAL,
                         'pid': os.getpid()})
    worker = threading.Thread(target=monitor.work, name='local-face-greeting', daemon=True)
    worker.start()
    try:
        # Keep answering status while the worker finishes any pending read.
        while worker.is_alive():
            server.handle_request()
        worker.join()
    finally:
        server.server_close()
        atomic_json(runtime / 'last-status.json', monitor.status())
        try:
            if json.loads(session.read_text(encoding='utf-8')).get('run_id') == run_id:
                session.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--duration', type=float, default=0)
    parser.add_argument('--quiet-start', action='store_true')
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if args.duration < 0:
        parser.error('duration must be nonnegative')
    serve(args.dry_run, args.duration, args.quiet_start, args.run_id)
