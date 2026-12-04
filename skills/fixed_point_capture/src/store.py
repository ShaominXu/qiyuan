"""落盘：会话目录、帧命名、清单与配额。

为什么要有 "会话" 这一层：
延时摄影的后期需要三样东西——稳定的帧顺序、每帧的真实拍摄时刻、
以及拍摄参数（曝光/增益）。散落一地的 IMG_001.jpg 无法还原任何一样，
所以每一轮拍摄是一个自包含的目录，自带 session.json + shots.jsonl。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class ShotRecord:
    """一帧的元数据。字段名对齐 CaptureJpegImage 的响应，方便回溯。"""

    seq: int
    plan_epoch: float          # 计划时刻
    shot_epoch: float          # 实际拿到帧的时刻
    drift_ms: float            # 实际 - 计划，用于评估排程稳定性
    latency_ms: float          # 服务调用耗时
    path: str
    bytes: int
    ok: bool = True
    error: str = ""
    camera_id: str = ""
    form: str = "unknown"      # quadruped / biped / unknown
    flip: str = "none"         # exif / physical / none
    width: int = 0
    height: int = 0
    exposure: int = 0
    gain: int = 0
    battery: Optional[int] = None
    charging: bool = False
    extra: dict = field(default_factory=dict)


class QuotaExceeded(RuntimeError):
    pass


class SessionWriter:
    """一个拍摄会话 = 一个目录。"""

    def __init__(self, root: str, tag: str = "", params: Optional[dict] = None):
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        name = f"{stamp}_{tag}" if tag else stamp
        self.dir = os.path.join(root, name)
        self.frames_dir = os.path.join(self.dir, "frames")
        os.makedirs(self.frames_dir, exist_ok=True)
        self._jsonl = os.path.join(self.dir, "shots.jsonl")
        self._params = params or {}
        self._records: list[ShotRecord] = []
        self._bytes_written = 0
        self.started_epoch = time.time()
        self._write_session(state="running", summary=None)

    # -- 写 -------------------------------------------------------------

    def frame_path(self, seq: int, epoch: float) -> str:
        ms = int(epoch * 1000)
        return os.path.join(self.frames_dir, f"{seq:05d}_{ms}.jpg")

    def save_frame(self, seq: int, epoch: float, data: bytes) -> str:
        path = self.frame_path(seq, epoch)
        with open(path, "wb") as f:
            f.write(data)
        self._bytes_written += len(data)
        return path

    def record(self, rec: ShotRecord) -> None:
        self._records.append(rec)
        with open(self._jsonl, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")

    # -- 配额 -----------------------------------------------------------

    @property
    def bytes_written(self) -> int:
        return self._bytes_written

    def check_quota(self, max_total_mb: float) -> None:
        if max_total_mb <= 0:
            return
        if self._bytes_written > max_total_mb * 1024 * 1024:
            raise QuotaExceeded(
                f"已写入 {self._bytes_written / 1048576:.1f} MB，超过上限 {max_total_mb:g} MB"
            )

    # -- 收尾 -----------------------------------------------------------

    def close(self, state: str, summary: Optional[dict[str, Any]] = None) -> str:
        self._write_session(state=state, summary=summary)
        self._write_csv()
        return self.dir

    def _write_session(self, state: str, summary: Optional[dict[str, Any]]) -> None:
        payload = {
            "schema": "fixed_point_capture/session@1",
            "state": state,
            "started_epoch": self.started_epoch,
            "started_local": time.strftime(
                "%Y-%m-%dT%H:%M:%S", time.localtime(self.started_epoch)
            ),
            "params": self._params,
            "frames_dir": "frames",
            "shots": "shots.jsonl",
            "summary": summary or {},
        }
        with open(os.path.join(self.dir, "session.json"), "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    def _write_csv(self) -> None:
        """给外部 ffmpeg / Excel 用的扁平整形。"""
        path = os.path.join(self.dir, "frames.csv")
        cols = [
            "seq", "plan_epoch", "shot_epoch", "drift_ms", "latency_ms",
            "path", "bytes", "ok", "form", "flip", "width", "height",
            "exposure", "gain", "battery",
        ]
        with open(path, "w", encoding="utf-8") as f:
            f.write(",".join(cols) + "\n")
            for r in self._records:
                row = asdict(r)
                vals = []
                for c in cols:
                    v = row.get(c, "")
                    if isinstance(v, str) and ("," in v or '"' in v):
                        v = '"' + v.replace('"', '""') + '"'
                    vals.append(str(v))
                f.write(",".join(vals) + "\n")
