"""Read-only RTSP decoder. Latest JPEG stays in RAM; no recording."""
import shutil
import subprocess
import threading
import time

CAMERAS = ('head_stereo_left', 'head_stereo_right')


class JpegFrames:
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data):
        self.buffer.extend(data)
        frames = []
        while True:
            start = self.buffer.find(b'\xff\xd8')
            if start < 0:
                self.buffer[:] = self.buffer[-1:]
                break
            if start:
                del self.buffer[:start]
            end = self.buffer.find(b'\xff\xd9', 2)
            if end < 0:
                if len(self.buffer) > 4_000_000:
                    self.buffer.clear()
                    raise ValueError('视频帧超过大小限制')
                break
            frames.append(bytes(self.buffer[:end+2]))
            del self.buffer[:end+2]
        return frames


class Camera:
    def __init__(self):
        self.lock = threading.RLock()
        self.process = None
        self.selected = CAMERAS[0]
        self.host = None
        self.frame = None
        self.frame_time = self.access = self.started = 0
        self.sequence = 0
        self.error = None
        self.closed = threading.Event()
        threading.Thread(target=self.watch, daemon=True).start()

    def start(self, host, selected):
        if selected not in CAMERAS:
            raise ValueError('无效摄像头')
        with self.lock:
            self.access = time.monotonic()
            if self.host == host and self.selected == selected:
                if self.process and self.process.poll() is None:
                    return
                if time.monotonic()-self.started < 5:
                    return
            self.stop()
            self.host, self.selected = host, selected
            self.access = self.started = time.monotonic()
            ffmpeg = shutil.which('ffmpeg')
            if not ffmpeg:
                self.error = '本机未安装 FFmpeg，无法解码视频'
                return
            self.error = None
            self.process = subprocess.Popen([
                ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error',
                '-rtsp_transport', 'tcp', '-timeout', '5000000',
                '-i', f'rtsp://{host}:2554/live_{selected}',
                '-an', '-vf', 'fps=8,scale=960:-2', '-q:v', '5',
                '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1'],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            process = self.process
            threading.Thread(target=self.read, args=(process,), daemon=True).start()
            threading.Thread(target=self.read_error, args=(process,), daemon=True).start()

    def read_error(self, process):
        try:
            for line in process.stderr:
                with self.lock:
                    if self.process is process:
                        self.error = '相机未提供可用视频：' + line.decode(errors='replace').strip()[:240]
        finally:
            process.stderr.close()

    def read(self, process):
        frames = JpegFrames()
        try:
            while data := process.stdout.read1(65536):
                for jpeg in frames.feed(data):
                    with self.lock:
                        if self.process is not process:
                            return
                        self.frame = jpeg
                        self.frame_time = time.monotonic()
                        self.sequence += 1
                        self.error = None
        except Exception as exc:
            with self.lock:
                if self.process is process:
                    self.error = str(exc)
        finally:
            process.stdout.close()
            with self.lock:
                if self.process is process:
                    self.error = self.error or '视频连接已结束，请重试'

    def latest(self):
        with self.lock:
            self.access = time.monotonic()
            age = time.monotonic()-self.frame_time
            if self.frame is None or age > 2:
                return None, self.error or '正在等待实时画面…', self.sequence
            return self.frame, None, self.sequence

    def stop(self):
        with self.lock:
            process, self.process = self.process, None
            self.frame = None
            self.frame_time = 0
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=1)

    def watch(self):
        while not self.closed.wait(1):
            with self.lock:
                if self.process and time.monotonic()-self.access > 8:
                    self.stop()

    def close(self):
        self.closed.set()
        self.stop()
