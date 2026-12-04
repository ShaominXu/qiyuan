"""PCM framing shared by the SSH capture bridge and its offline tests."""
import array
import struct
import sys

RATE = 48000


def select_profile(sources, default_source, mode):
    if mode != 'speaker':
        raise ValueError('仅允许扬声器回采，不采集现场麦克风')
    physical = [s for s in sources if not s['name'].endswith('.monitor')]
    builtin = next((s for s in physical if 'aw89403' in s['name']), None)
    if builtin:
        selected, channels, indexes = builtin, 8, [0, 1]
        method = 'builtin-loopback-ch1-2'
    else:
        selected = next((s for s in sources if s['name'].endswith('.monitor')), None)
        if not selected:
            raise RuntimeError('未发现扬声器回采源；不会退回现场麦克风')
        channels, indexes, method = 2, [0, 1], 'pulse-monitor'
    return dict(device=selected['name'], channels=channels, indexes=indexes,
                source=mode, method=method, rate=RATE, format='s16le',
                muted=selected.get('mute', False))


class Mixer:
    def __init__(self, channels, indexes, gain=1):
        if not 1 <= channels <= 32 or not indexes or any(i < 0 or i >= channels for i in indexes):
            raise ValueError('Invalid channel mapping')
        if not .1 <= gain <= 10:
            raise ValueError('Invalid gain')
        self.channels, self.indexes, self.gain = channels, indexes, gain
        self.pending = b''

    def feed(self, data):
        data = self.pending + data
        size = len(data) // (self.channels * 2) * (self.channels * 2)
        self.pending = data[size:]
        samples = array.array('h')
        samples.frombytes(data[:size])
        if sys.byteorder != 'little':
            samples.byteswap()
        output = array.array('h', (max(-32768, min(32767, round(
            sum(samples[start + i] for i in self.indexes) / len(self.indexes) * self.gain)))
            for start in range(0, len(samples), self.channels)))
        if sys.byteorder != 'little':
            output.byteswap()
        return output.tobytes()


def wav_header():
    # The unknown-length RIFF convention is supported by FFmpeg's WAV demuxer.
    return struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', 0xffffffff, b'WAVE',
                       b'fmt ', 16, 1, 1, RATE, RATE * 2, 2, 16, b'data', 0xffffffff)
