#!/usr/bin/env python3
"""本地双目实时画面：SSH 跑机载取流脚本，解析长度前缀协议。

每帧格式：[1B tag]['L'|'R'][4B big-endian 长度][JPEG]
"""
from __future__ import annotations

import shlex
import struct
import threading
import time

TAGS = {0x4C: "head_stereo_left", 0x52: "head_stereo_right"}


class LiveStream:
    def __init__(self):
        self.lock = threading.RLock()
        self.stdout = None
        self.frames = {"head_stereo_left": None, "head_stereo_right": None}
        self.frame_time = {"head_stereo_left": 0.0, "head_stereo_right": 0.0}
        self.seq = {"head_stereo_left": 0, "head_stereo_right": 0}
        self.error = None
        self.access = 0.0
        self.closed = threading.Event()
        threading.Thread(target=self._watch, daemon=True).start()

    def start(self, client, cameras: list[str], script_path: str, ros_setup: str):
        with self.lock:
            self.access = time.monotonic()
            if self.stdout is not None:
                return
            self.error = None
        cam_arg = " ".join(shlex.quote(c) for c in cameras)
        command = (
            f"source {shlex.quote(ros_setup)} && "
            f"python3 -u {shlex.quote(script_path)} "
            f"--cameras {cam_arg} --fps 1"
        )
        stdin, stdout, stderr = self.stdout_exec(client, command)
        stdin.close()
        with self.lock:
            self.stdout = stdout
        threading.Thread(target=self._read, args=(stdout,), daemon=True).start()
        threading.Thread(target=self._read_err, args=(stderr,), daemon=True).start()

    @staticmethod
    def stdout_exec(client, command):
        return client.exec_command(command, get_pty=False)

    def _read(self, stream):
        buf = bytearray()
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    if len(buf) < 5:
                        break
                    tag = buf[0]
                    if tag not in TAGS:
                        del buf[0]
                        continue
                    length = struct.unpack(">I", bytes(buf[1:5]))[0]
                    if length > 8_000_000:
                        del buf[0]
                        continue
                    if len(buf) < 5 + length:
                        break
                    jpeg = bytes(buf[5:5 + length])
                    del buf[:5 + length]
                    camera = TAGS[tag]
                    with self.lock:
                        self.frames[camera] = jpeg
                        self.frame_time[camera] = time.monotonic()
                        self.seq[camera] += 1
                        self.error = None
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
        finally:
            with self.lock:
                if self.stdout is stream:
                    self.stdout = None

    def _read_err(self, stream):
        try:
            for raw in stream:
                line = raw.strip()
                if line:
                    with self.lock:
                        self.error = line[:240]
        except Exception:
            pass

    def latest(self, camera: str):
        with self.lock:
            self.access = time.monotonic()
            age = time.monotonic() - self.frame_time.get(camera, 0.0)
            frame = self.frames.get(camera)
            if frame is None or age > 4:
                return None, self.error or "正在等待实时画面…", self.seq.get(camera, 0)
            return frame, None, self.seq.get(camera, 0)

    def stop(self):
        with self.lock:
            stream, self.stdout = self.stdout, None
            self.frames = {"head_stereo_left": None, "head_stereo_right": None}
            self.frame_time = {"head_stereo_left": 0.0, "head_stereo_right": 0.0}
        if stream is not None:
            try:
                stream.channel.close()
            except Exception:
                pass

    def _watch(self):
        while not self.closed.wait(1):
            with self.lock:
                idle = self.stdout is not None and time.monotonic() - self.access > 8
            if idle:
                self.stop()

    def close(self):
        self.closed.set()
        self.stop()
