"""Stream robot speech transcripts over the authenticated SSH session."""

import shlex
import sys
from pathlib import Path
from threading import Thread

from ssh_transport import close, connect


def legacy_listen():
    source = Path(__file__).with_name('listen_voice_remote.py').read_text(encoding='utf-8')
    command = (
        'source /opt/ros/humble/setup.bash >/dev/null && '
        'source /robot/software/interface/setup.bash >/dev/null && '
        'exec /usr/bin/python3 -B -u -c ' + shlex.quote(source)
    )
    if '--ready' in sys.argv[1:]:
        command += ' --ready'
    if '--all' in sys.argv[1:]:
        command += ' --all'
    activate = '--activate' in sys.argv[1:]
    if activate:
        command += ' --activate'
    ssh = connect()
    with ssh.get_transport().open_session(timeout=10) as channel:
        channel.set_combine_stderr(False)
        channel.exec_command('bash -c ' + shlex.quote(command))
        if activate:
            def relay_activation():
                if sys.stdin.buffer.readline() == b'start\n':
                    channel.sendall(b'start\n')
                else:
                    channel.shutdown_write()

            Thread(target=relay_activation, daemon=True).start()

        # Keep the remote stdin open until this session closes.
        def relay_errors():
            with channel.makefile_stderr('rb') as errors:
                for line in errors:
                    sys.stderr.buffer.write(line)
                    sys.stderr.buffer.flush()

        relay = Thread(target=relay_errors, daemon=True)
        relay.start()
        with channel.makefile('rb') as events:
            for line in events:
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
        relay.join()
        status = channel.recv_exit_status()
        raise RuntimeError(f'Voice subscription ended unexpectedly (SSH status {status}).')


def listen():
    import os
    if os.environ.get('PRIME_SESSION_MODE') == 'legacy':
        return legacy_listen()
    import json
    import threading
    from session_client import operation
    activate = '--activate' in sys.argv[1:]
    opened = operation('voice_open', {'activate': activate, 'all': '--all' in sys.argv[1:]})
    subscription = opened['subscription']
    print(json.dumps({'event': 'ready'}), flush=True)
    start = threading.Event()
    if activate:
        def read_start():
            if sys.stdin.buffer.readline() == b'start\n':
                start.set()
        threading.Thread(target=read_start, daemon=True).start()
    activated = False
    try:
        while True:
            if activate and not activated and start.is_set():
                result = operation('voice_activate', {'subscription': subscription})
                print(json.dumps(result), flush=True)
                activated = True
            result = operation('voice_events', {'subscription': subscription})
            for value in result['events']:
                print(json.dumps(value, ensure_ascii=False), flush=True)
    finally:
        try:
            operation('voice_close', {'subscription': subscription})
        except Exception:
            pass


if __name__ == '__main__':
    try:
        listen()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print(f'listen-voice: {error}', file=sys.stderr)
        sys.exit(1)
    finally:
        close()
