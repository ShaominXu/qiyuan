#!/usr/bin/env python3
"""定点拍摄控制台（loopback-only）。

用 SSH 私钥连接机器人，跑 skills/fixed_point_capture 技能：
  * 点按钮拍照（单张 / 连拍 / 定时 / 语音）
  * 可选的实时摄像头画面（默认关闭，由界面开关控制）
  * 浏览、查看已拍下的照片（从机载会话目录读取，不落地录像）

仅监听 127.0.0.1，不面向公网。
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import re
import secrets
import shlex
import sys
import threading
import time
import urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import paramiko

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent

from live_stream import LiveStream  # noqa: E402

DEFAULT_HOST = "172.168.52.60"
DEFAULT_USER = "run"
DEFAULT_KEY = REPO / "robot_key" / "QY02BCH2610100762_soc0" / "id_ed25519"
REMOTE_SKILL_DIR = "/home/run/fixed_point_capture"
REMOTE_OUT_DIR = "/robot/data/fixed_point_capture"
REMOTE_STREAM_SCRIPT = "/home/run/robot_camera_stream.py"
ROS_SETUP = "/robot/software/interface/setup.bash"

SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
CAMERAS = ("head_stereo_left", "head_stereo_right")


class CaptureConflict(Exception):
    pass


class CaptureConsole:
    def __init__(self, host: str, username: str, key_path: Path):
        self.host = host
        self.username = username
        self.key_path = key_path
        self.lock = threading.RLock()
        self.client: paramiko.SSHClient | None = None
        self.connected = False
        self.connecting = False
        self.error: str | None = None
        self.generation = 0
        self.sessions: list[dict] = []
        self.sessions_at = 0.0
        self.sessions_ttl = 3.0
        self.capture_job: dict | None = None
        self.capture_channel = None
        self.camera = LiveStream()
        self.camera_enabled = False
        self.shutdown_event = threading.Event()
        threading.Thread(target=self._watchdog, daemon=True).start()

    # -- SSH -----------------------------------------------------------------

    def connect(self):
        with self.lock:
            if self.connected or self.connecting:
                return
            self.connecting = True
            self.error = None
            self.generation += 1
            generation = self.generation
        threading.Thread(target=self._connect, args=(generation,), daemon=True).start()

    def _connect(self, generation: int):
        client = paramiko.SSHClient()
        try:
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(
                self.host,
                username=self.username,
                key_filename=str(self.key_path),
                timeout=8,
                auth_timeout=8,
                banner_timeout=8,
                allow_agent=False,
                look_for_keys=False,
            )
            client.get_transport().set_keepalive(5)
            with self.lock:
                if generation != self.generation:
                    client.close()
                    return
                self.client = client
                self.connected = True
                self.connecting = False
                self.error = None
        except Exception as exc:
            with self.lock:
                if generation == self.generation:
                    self.connected = False
                    self.connecting = False
                    self.client = None
                    self.error = str(exc) or type(exc).__name__
            client.close()
            return
        self.refresh_sessions(force=True)

    def disconnect(self):
        with self.lock:
            self.generation += 1
            self.connected = self.connecting = False
            client = self.client
            self.client = None
            self.sessions = []
        if client:
            client.close()
        self.camera.stop()
        self.camera_enabled = False

    def _ensure_client(self):
        with self.lock:
            if not self.connected or self.client is None:
                raise CaptureConflict("机器人尚未连接")
            return self.client

    def _watchdog(self):
        while not self.shutdown_event.wait(1):
            with self.lock:
                client = self.client
                connected = self.connected
            if client and connected and client.get_transport() is not None:
                if not client.get_transport().is_active():
                    with self.lock:
                        self.connected = False
                        self.client = None
                        self.error = "SSH 连接已断开"
                    self.camera.stop()
                    self.camera_enabled = False

    # -- 会话 / 照片 ---------------------------------------------------------

    def _sftp(self, fn):
        client = self._ensure_client()
        sftp = client.open_sftp()
        try:
            return fn(sftp)
        finally:
            sftp.close()

    def refresh_sessions(self, force: bool = False):
        with self.lock:
            if (
                not force
                and self.sessions
                and time.monotonic() - self.sessions_at < self.sessions_ttl
            ):
                return self.sessions
        try:

            def _list(sftp):
                sessions = []
                try:
                    entries = sftp.listdir_attr(REMOTE_OUT_DIR)
                except IOError:
                    return []
                for entry in sorted(entries, key=lambda e: e.filename, reverse=True):
                    if not SAFE_NAME.fullmatch(entry.filename):
                        continue
                    session_dir = f"{REMOTE_OUT_DIR}/{entry.filename}"
                    photos = []
                    summary = None
                    try:
                        for fe in sorted(
                            sftp.listdir_attr(f"{session_dir}/frames"),
                            key=lambda e: e.filename,
                        ):
                            if fe.filename.lower().endswith((".jpg", ".jpeg")):
                                photos.append(
                                    {
                                        "file": fe.filename,
                                        "size": fe.st_size,
                                        "mtime": int(fe.st_mtime),
                                    }
                                )
                    except IOError:
                        photos = []
                    try:
                        with sftp.open(f"{session_dir}/session.json", "r") as fh:
                            summary = json.load(fh).get("summary")
                    except (IOError, ValueError):
                        summary = None
                    if photos or summary:
                        sessions.append(
                            {
                                "name": entry.filename,
                                "mtime": int(entry.st_mtime),
                                "photos": photos,
                                "summary": summary,
                            }
                        )
                return sessions

            sessions = self._sftp(_list)
        except Exception:
            sessions = self.sessions
        with self.lock:
            self.sessions = sessions
            self.sessions_at = time.monotonic()
            return list(self.sessions)

    def photo_bytes(self, session: str, filename: str) -> bytes:
        if not SAFE_NAME.fullmatch(session) or not SAFE_NAME.fullmatch(filename):
            raise ValueError("无效的文件名")
        return self._sftp(
            lambda sftp: sftp.open(
                f"{REMOTE_OUT_DIR}/{session}/frames/{filename}", "rb"
            ).read()
        )

    # -- 拍照 -----------------------------------------------------------------

    def start_capture(self, body: dict) -> dict:
        voice = bool(body.get("voice"))
        if not voice:
            count = int(body.get("count", 1))
            if not 1 <= count <= 50:
                raise ValueError("张数需在 1~50 之间")
        else:
            count = 1
        interval = float(body.get("interval", 10))
        if interval < 1:
            raise ValueError("间隔至少 1 秒")
        voice_timeout = float(body.get("voice_timeout", 30))
        if not 1 <= voice_timeout <= 600:
            raise ValueError("语音等待时间需在 1~600 秒之间")
        camera = body.get("camera", "head_stereo_left")
        if camera not in CAMERAS:
            raise ValueError("无效摄像头")
        tag = str(body.get("tag", "")).strip()
        if tag and not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", tag):
            raise ValueError("标签仅限字母、数字、下划线、短横线")
        flash = bool(body.get("flash"))
        emotion = bool(body.get("emotion"))
        tts = bool(body.get("tts"))

        with self.lock:
            if self.capture_job and self.capture_job.get("status") == "running":
                raise CaptureConflict("已有拍摄任务执行中")
            self.capture_channel = None
            self.capture_job = {
                "status": "running",
                "message": "正在启动语音识别…" if voice else "正在准备拍摄…",
                "log": deque(maxlen=200),
                "result_session": None,
                "started": time.time(),
                "voice": voice,
                "stop_requested": False,
            }

        args = []
        if voice:
            args.append("--voice")
            args.append("--voice-once")
            args.append(f"--voice-timeout {voice_timeout:g}")
        else:
            args.append(f"--count {count}")
            if count > 1:
                args.append(f"--interval {interval:g}")
        args.append(f"--camera {camera}")
        args.append(f"--out {shlex.quote(REMOTE_OUT_DIR)}")
        if not flash:
            args.append("--no-flash")
        if not emotion:
            args.append("--no-emotion")
        if not tts:
            args.append("--no-tts")
        if tag:
            args.append(f"--tag {shlex.quote(tag)}")

        command = (
            f"source {shlex.quote(ROS_SETUP)} && "
            f"cd {shlex.quote(REMOTE_SKILL_DIR)} && "
            "python3 -u main.py " + " ".join(args)
        )
        threading.Thread(target=self._run_capture, args=(command,), daemon=True).start()
        return dict(self.capture_job, log=list(self.capture_job["log"]))

    def _run_capture(self, command: str):
        client = self._ensure_client()

        def log(message: str):
            with self.lock:
                if self.capture_job is not None:
                    self.capture_job["log"].append(message)

        log("$ " + command)
        try:
            stdin, stdout, _stderr = client.exec_command(command, get_pty=True)
            with self.lock:
                self.capture_channel = stdin
            # 不关闭 stdin：语音模式下需要靠它发 Ctrl-C 停止。
            for raw in stdout:
                line = raw.rstrip("\r\n")
                if line:
                    log(line[:500])
            exit_status = stdout.channel.recv_exit_status()
            with self.lock:
                job = self.capture_job
                stopped = bool(job.get("stop_requested")) if job else False
            if stopped:
                with self.lock:
                    if job is not None:
                        job["status"] = "cancelled"
                        job["message"] = "已停止"
            elif exit_status == 0:
                with self.lock:
                    if job is not None:
                        job["status"] = "done"
                        job["message"] = "拍摄完成"
            else:
                with self.lock:
                    if job is not None:
                        job["status"] = "failed"
                        job["message"] = f"拍摄退出码 {exit_status}"
        except Exception as exc:
            with self.lock:
                if self.capture_job is not None and self.capture_job.get("status") == "running":
                    self.capture_job["status"] = "failed"
                    self.capture_job["message"] = f"拍摄失败：{exc}"
        finally:
            with self.lock:
                self.capture_channel = None
            try:
                sessions = self.refresh_sessions(force=True)
            except Exception:
                sessions = []
            with self.lock:
                if self.capture_job is not None:
                    if self.capture_job["status"] == "running":
                        self.capture_job["status"] = "failed"
                        self.capture_job["message"] = "拍摄意外结束"
                    if sessions and self.capture_job["status"] in ("done", "failed"):
                        self.capture_job["result_session"] = sessions[0]["name"]
                        self.capture_job["message"] = (
                            f"{self.capture_job['message']} · {sessions[0]['name']}"
                        )

    def stop_capture(self):
        with self.lock:
            job = self.capture_job
            if not job or job.get("status") != "running":
                raise CaptureConflict("没有进行中的拍摄")
            job["stop_requested"] = True
            channel = self.capture_channel
        if channel:
            try:
                channel.write("\x03")
                channel.flush()
            except Exception:
                pass

    def set_camera(self, enabled: bool):
        if not self.connected:
            raise CaptureConflict("机器人尚未连接")
        if enabled:
            client = self._ensure_client()
            self.camera.start(
                client,
                list(CAMERAS),
                REMOTE_STREAM_SCRIPT,
                ROS_SETUP,
            )
        else:
            self.camera.stop()
        self.camera_enabled = bool(enabled)

    # -- 快照 -----------------------------------------------------------------

    def snapshot(self) -> dict:
        self.refresh_sessions()
        with self.lock:
            capture = dict(self.capture_job) if self.capture_job else None
            if capture is not None:
                capture = {**capture, "log": list(capture.get("log", []))}
            return {
                "connected": self.connected,
                "connecting": self.connecting,
                "host": self.host,
                "username": self.username,
                "error": self.error,
                "camera_enabled": self.camera_enabled,
                "sessions": list(self.sessions),
                "capture": capture,
            }


class Handler(BaseHTTPRequestHandler):
    server_version = "QiyuanCaptureConsole/1.0"

    def log_message(self, *_):
        pass

    def respond(self, code, payload, content_type="application/json; charset=utf-8"):
        if isinstance(payload, (dict, list)):
            raw = json.dumps(payload, ensure_ascii=False).encode()
        elif isinstance(payload, str):
            raw = payload.encode()
        else:
            raw = payload
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(raw)

    def local_request(self) -> bool:
        host = self.headers.get("Host", "")
        allowed = {
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
        }
        origin = self.headers.get("Origin")
        return host in allowed and (
            not origin or origin in {"http://" + h for h in allowed}
        )

    def authed(self) -> bool:
        return secrets.compare_digest(
            self.headers.get("X-Console-Token", ""), self.server.token
        )

    def do_GET(self):
        if not self.local_request():
            return self.respond(403, {"error": "仅限本机访问"})
        if self.path == "/api/bootstrap":
            return self.respond(
                200,
                {
                    "token": self.server.token,
                    "host": self.server.console.host,
                    "username": self.server.console.username,
                },
            )
        if self.path == "/api/state":
            return self.respond(200, self.server.console.snapshot())
        if self.path.startswith("/api/camera/frame"):
            if not self.authed():
                return self.respond(403, {"error": "控制会话无效，请刷新页面"})
            console = self.server.console
            if not console.connected:
                return self.respond(503, {"error": "请先连接机器人"})
            if not console.camera_enabled:
                return self.respond(503, {"error": "相机连接未开启"})
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            camera = (query.get("camera") or ["head_stereo_left"])[0]
            if camera not in CAMERAS:
                return self.respond(400, {"error": "无效摄像头"})
            frame, error, _seq = console.camera.latest(camera)
            if frame is None:
                return self.respond(503, {"error": error})
            return self.respond(200, frame, "image/jpeg")
        if self.path.startswith("/api/photo?"):
            if not self.authed():
                return self.respond(403, {"error": "控制会话无效，请刷新页面"})
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            session = (query.get("session") or [""])[0]
            filename = (query.get("file") or [""])[0]
            try:
                data = self.server.console.photo_bytes(session, filename)
            except CaptureConflict as exc:
                return self.respond(409, {"error": str(exc)})
            except (ValueError, IOError, OSError) as exc:
                return self.respond(404, {"error": str(exc)})
            return self.respond(200, data, "image/jpeg")
        files = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}
        filename = files.get(self.path)
        if filename is None:
            return self.respond(404, {"error": "未找到"})
        target = ROOT / "static" / filename
        ctype = (mimetypes.guess_type(filename)[0] or "text/plain") + "; charset=utf-8"
        return self.respond(200, target.read_bytes(), ctype)

    def do_POST(self):
        if not self.local_request() or not self.authed():
            return self.respond(403, {"error": "控制会话无效，请刷新页面"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ValueError("请求大小无效")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("无效请求")
            console = self.server.console
            if self.path == "/api/connect":
                console.connect()
            elif self.path == "/api/disconnect":
                console.disconnect()
            elif self.path == "/api/capture":
                return self.respond(202, console.start_capture(body))
            elif self.path == "/api/stop":
                console.stop_capture()
            elif self.path == "/api/camera/enable":
                console.set_camera(bool(body.get("enabled")))
            elif self.path == "/api/refresh":
                console.refresh_sessions(force=True)
            else:
                return self.respond(404, {"error": "未找到"})
            self.respond(200, {"ok": True})
        except CaptureConflict as exc:
            self.respond(409, {"error": str(exc)})
        except (ValueError, TypeError, KeyError) as exc:
            self.respond(400, {"error": str(exc)})
        except Exception as exc:
            self.respond(500, {"error": "操作失败：" + str(exc)})


def main():
    parser = argparse.ArgumentParser(description="定点拍摄控制台")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--username", default=DEFAULT_USER)
    parser.add_argument("--key", default=str(DEFAULT_KEY))
    parser.add_argument("--no-autoconnect", action="store_true")
    args = parser.parse_args()

    key_path = Path(args.key).expanduser()
    if not key_path.exists():
        raise SystemExit(f"找不到 SSH 私钥：{key_path}")

    console = CaptureConsole(args.host, args.username, key_path)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.console = console
    server.token = secrets.token_urlsafe(32)
    if not args.no_autoconnect:
        console.connect()
    print(f"定点拍摄控制台：http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        console.shutdown_event.set()
        console.camera.close()
        console.disconnect()
        server.server_close()


if __name__ == "__main__":
    main()
