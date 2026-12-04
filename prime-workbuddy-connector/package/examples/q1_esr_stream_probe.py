"""Experimental ROS 2 publisher for the Q1 Tingxie ESR 2.0.16.6 ABI."""

import argparse
import array
import ctypes as c
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import time
import wave

import rclpy
from rclpy.duration import Duration
from std_msgs.msg import String

BASE = Path('/robot/software/aimrt_agent')
CONFIG = BASE / 'bin/cfg/q1/iflytek_esr_config.json'
LIBRARY = BASE / 'bin/iflytek_esr_demo/lib/libtingxie_sdk.so.2.0.16.6'
TOPIC = '/prime/asr/experimental'
Callback = c.CFUNCTYPE(None, c.c_char_p, c.c_int, c.c_void_p)


class InitConfig(c.Structure):
    # Layout verified against the Q1 demo linked to this exact SDK version.
    _fields_ = [
        ('engine', c.c_char_p), ('audio_dump', c.c_char_p),
        ('sample_rate', c.c_int), ('punctuation', c.c_int),
        ('normalization', c.c_int), ('reserved28', c.c_int),
        ('hotwords', c.c_char_p), ('nbest', c.c_int), ('vad_mode', c.c_int),
        ('reserved48', c.c_byte * 24),
        ('result_format', c.c_char_p), ('auth_appid', c.c_char_p),
        ('auth_sn', c.c_char_p), ('auth_library', c.c_char_p),
        ('license', c.c_char_p), ('corrections', c.c_char_p),
    ]


def bind():
    if platform.machine() != 'aarch64' or c.sizeof(InitConfig) != 120:
        raise RuntimeError('This prototype requires the verified Q1 aarch64 ABI.')
    sdk = c.CDLL(str(LIBRARY))
    sdk.tx_asr_version.restype = c.c_char_p
    if sdk.tx_asr_version() != b'2.0.16.6':
        raise RuntimeError('Unexpected ESR version.')
    sdk.tx_asr_init.argtypes = [c.POINTER(InitConfig)]
    sdk.tx_asr_create.argtypes = [c.POINTER(c.c_void_p), Callback, c.c_void_p]
    sdk.tx_asr_write.argtypes = [c.c_void_p, c.c_char_p, c.c_size_t]
    sdk.tx_asr_finish.argtypes = [c.c_void_p]
    sdk.tx_asr_destroy.argtypes = [c.c_void_p]
    sdk.tx_asr_shutdown.argtypes = []
    return sdk


def settings(directory, enable_vad):
    values = json.loads(CONFIG.read_text())

    def resolve(key):
        return (CONFIG.parent / values[key]).resolve(strict=True)

    license_file = directory / 'device_license'
    shutil.copyfile(resolve('license_file'), license_file)
    return InitConfig(
        engine=os.fsencode(resolve('engine_path')),
        sample_rate=values['sample_rate'],
        punctuation=int(values['enable_punctuation']),
        normalization=int(values['enable_number_normalization']),
        hotwords=os.fsencode(resolve('hotword_file')),
        nbest=values['nbest'],
        vad_mode=1 if enable_vad else -1,
        result_format=values['result_format'].encode(),
        auth_appid=values['auth_appid'].encode(),
        auth_sn=values['auth_sn'].encode(),
        auth_library=os.fsencode(resolve('auth_lib_path')),
        license=os.fsencode(license_file),
        corrections=os.fsencode(resolve('correction_file')),
    )


def check(operation, status):
    if status:
        raise RuntimeError(f'{operation} failed (status {status})')


def merge_partials(partials):
    segments = []
    current = ''
    for record in partials:
        candidate = record['text'].strip()
        if not candidate:
            continue
        if current and candidate in current:
            continue
        # Containment and a shared start indicate an update to the same segment.
        if (current and current not in candidate
                and not current.startswith(candidate[0])
                and len(candidate) * 2 <= len(current)):
            segments.append(current)
        current = candidate
    if current:
        segments.append(current)
    return '，'.join(segments)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wav', type=Path, nargs='?')
    parser.add_argument('--mic', action='store_true')
    parser.add_argument('--vad', action='store_true', help='Enable original SDK VAD.')
    args = parser.parse_args()
    if bool(args.wav) == args.mic:
        parser.error('Select a WAV file or --mic.')
    sdk = bind()
    rclpy.init(args=[])
    node = rclpy.create_node('prime_q1_esr_stream_probe')
    publisher = node.create_publisher(String, TOPIC, 32)
    handle = c.c_void_p()
    phase = 'write'
    frames_sent = 0
    callbacks = []
    answer = None

    @Callback
    def on_result(text, final, _context):
        nonlocal answer
        payload = {
            'text': (text or b'').decode('utf-8', errors='replace'),
            'is_final': bool(final),
            'sdk_status': final,
            'phase': phase,
            'input_seconds': round(frames_sent / 16000, 3),
        }
        callbacks.append(payload)
        if args.vad and final and answer is None:
            partials = [
                record for record in callbacks
                if not record['is_final'] and record['text'].strip()
            ]
            if partials:
                nearest = partials[-1]
                answer = {
                    'event': 'answer',
                    'text': merge_partials(partials),
                    'is_final': True,
                    'partial_input_seconds': nearest['input_seconds'],
                    'input_seconds': payload['input_seconds'],
                    'partials': partials,
                }
                publisher.publish(String(data=json.dumps(answer, ensure_ascii=False)))
                print(json.dumps(answer, ensure_ascii=False), flush=True)
        message = json.dumps(payload, ensure_ascii=False)
        publisher.publish(String(data=message))
        print(message, flush=True)

    try:
        with tempfile.TemporaryDirectory(prefix='prime-esr-stream-') as temporary:
            config = settings(Path(temporary), args.vad)
            check('tx_asr_init', sdk.tx_asr_init(c.byref(config)))
            try:
                check('tx_asr_create', sdk.tx_asr_create(c.byref(handle), on_result, None))
                try:
                    if args.mic:
                        command = ['parec', '--raw', '--channels=8', '--rate=48000', '--format=s16le',
                                   '--device=alsa_input.platform-aw89403_sound.pro-input-0',
                                   '--channel-map=aux0,aux1,aux2,aux3,aux4,aux5,aux6,aux7']
                        env = dict(os.environ, PULSE_SERVER='unix:/run/user/1000/pulse/native')
                        with subprocess.Popen(command, env=env, stdout=subprocess.PIPE) as recorder:
                            try:
                                for index in range(750):
                                    raw = recorder.stdout.read(30720)
                                    if len(raw) != 30720:
                                        raise RuntimeError('Incomplete microphone audio.')
                                    if index == 0:
                                        print('MIC_READY', flush=True)
                                    samples = array.array('h', raw)
                                    pcm = array.array('h', (
                                        sum(samples[offset + channel]
                                            for offset in (i, i + 8, i + 16) for channel in (4, 5)) // 6
                                        for i in range(0, len(samples), 24)
                                    )).tobytes()
                                    frames_sent += len(pcm) // 2
                                    check('tx_asr_write', sdk.tx_asr_write(handle, pcm, len(pcm)))
                                    if answer is not None:
                                        break
                            finally:
                                if recorder.poll() is None:
                                    recorder.terminate()
                    else:
                        with wave.open(str(args.wav), 'rb') as wav:
                            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
                                raise ValueError('Expected mono 16 kHz 16-bit PCM WAV.')
                            while pcm := wav.readframes(640):
                                frames_sent += len(pcm) // 2
                                check('tx_asr_write', sdk.tx_asr_write(handle, pcm, len(pcm)))
                                time.sleep(len(pcm) / 32000)
                    phase = 'finish'
                    check('tx_asr_finish', sdk.tx_asr_finish(handle))
                finally:
                    sdk.tx_asr_destroy(handle)
            finally:
                sdk.tx_asr_shutdown()
            publisher.wait_for_all_acked(Duration(seconds=1))
            print(json.dumps({
                'event': 'complete',
                'answer': answer['text'] if answer else None,
                'callbacks': callbacks,
            }, ensure_ascii=False), flush=True)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
