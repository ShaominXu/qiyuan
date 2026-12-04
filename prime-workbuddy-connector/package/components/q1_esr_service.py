"""Persistent Q1 streaming ASR server, reachable through a private Unix socket."""

import array
import ctypes as c
import json
import os
from pathlib import Path
import select
import signal
import socketserver
import subprocess
import threading
import time
import uuid

import rclpy
from std_msgs.msg import String
from q1_esr_stream_probe import Callback, bind, check, merge_partials, settings


def capture(sdk, publisher, seconds):
    callbacks = []
    partials = []
    answer = None
    phase = 'write'
    frames = 0
    event_id = str(uuid.uuid4())
    handle = c.c_void_p()

    @Callback
    def receive(raw, status, _context):
        nonlocal answer
        text = (raw or b'').decode('utf-8', errors='replace')
        event = {'text': text, 'is_final': status == 1, 'sdk_status': status,
                 'phase': phase, 'input_seconds': frames / 16000, 'event_id': event_id}
        callbacks.append(event)
        if status == 0 and text.strip():
            partials.append(event)
        if status == 1 and partials and answer is None:
            answer = merge_partials(partials)
        publisher.publish(String(data=json.dumps(event, ensure_ascii=False)))

    check('tx_asr_create', sdk.tx_asr_create(c.byref(handle), receive, None))
    try:
        command = ['parec', '--raw', '--channels=8', '--rate=48000', '--format=s16le',
                   '--device=alsa_input.platform-aw89403_sound.pro-input-0',
                   '--channel-map=aux0,aux1,aux2,aux3,aux4,aux5,aux6,aux7']
        env = dict(os.environ, PULSE_SERVER='unix:/run/user/1000/pulse/native')
        with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as recorder:
            try:
                deadline = time.monotonic() + seconds
                buffer = bytearray()
                while answer is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not select.select([recorder.stdout], [], [], remaining)[0]:
                        break
                    block = os.read(recorder.stdout.fileno(), 30720 - len(buffer))
                    if not block:
                        raise RuntimeError('Q1 microphone stream ended unexpectedly.')
                    buffer.extend(block)
                    if len(buffer) < 30720:
                        continue
                    samples = array.array('h', buffer)
                    buffer.clear()
                    pcm = array.array('h', (
                        sum(samples[offset + channel] for offset in (i, i + 8, i + 16)
                            for channel in (4, 5)) // 6
                        for i in range(0, len(samples), 24)
                    )).tobytes()
                    frames += len(pcm) // 2
                    check('tx_asr_write', sdk.tx_asr_write(handle, pcm, len(pcm)))
            finally:
                if recorder.poll() is None:
                    recorder.terminate()
        phase = 'finish'
        check('tx_asr_finish', sdk.tx_asr_finish(handle))
    finally:
        sdk.tx_asr_destroy(handle)
    if answer:
        publisher.publish(String(data=json.dumps({
            'event': 'answer', 'text': answer, 'is_final': True, 'event_id': event_id, 'language': 'zh',
        }, ensure_ascii=False)))
    return {'answer': answer, 'callbacks': callbacks, 'event_id': event_id, 'language': 'zh'}


def serve(directory):
    sdk = bind()
    config = settings(directory, True)
    rclpy.init(args=[], signal_handler_options=rclpy.signals.SignalHandlerOptions.NO)
    node = rclpy.create_node('prime_q1_esr')
    publisher = node.create_publisher(String, '/prime/asr/result', 32)

    class Request(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(5)
            try:
                request = json.loads(self.rfile.readline(4096))
                action = request['action']
                if action == 'status':
                    result = {'ready': True}
                elif action == 'capture':
                    seconds = request['seconds']
                    if type(seconds) is not int or not 1 <= seconds <= 60:
                        raise ValueError('Capture duration must be between 1 and 60 seconds.')
                    result = capture(sdk, publisher, seconds)
                elif action == 'stop':
                    result = {'stopped': True}
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                else:
                    raise ValueError('Unknown ESR request.')
            except Exception as error:
                result = {'ok': False, 'error': str(error)}
            self.wfile.write((json.dumps(result, ensure_ascii=False) + '\n').encode())

    def terminate(_signal, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    try:
        check('tx_asr_init', sdk.tx_asr_init(c.byref(config)))
        try:
            with socketserver.UnixStreamServer(str(directory / 'service.sock'), Request) as server:
                server.serve_forever()
        finally:
            try:
                sdk.tx_asr_shutdown()
            finally:
                (directory / 'service.sock').unlink(missing_ok=True)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    serve(Path(__file__).resolve().parent)
