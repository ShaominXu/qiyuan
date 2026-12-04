"""JPEG 帧处理：倒置画面的两种纠偏方式。

背景：双足形态下 head_stereo_left 物理上是倒装的，SDK 不做纠正。
拍延时可以容忍"后期旋转"，但一条流水线里混入两种朝向的帧，后面合视频
必然出错。所以这里在落盘前就把朝向统一掉。

两种方案：

physical  —— 用 Pillow 真转 180°，重新编码（quality 可调），掉一点画质，
             但所有软件看到都是正的，最保险。
exif      —— 不重新编码，只在 SOI 后面插一个 EXIF APP1 段写
             Orientation=3（Rotate 180）。零画质损失，但依赖看图软件
             尊重 EXIF；某些视频合成工具会忽略它。
none      —— 不处理（调试或已知朝向正常时用）。

默认 auto：优先 exif（无损），Pillow 不可用时 physical 会自动降级。
"""

from __future__ import annotations

import struct
from typing import Optional

SOI = b"\xff\xd8"
EXIF_MARKER = b"Exif\x00\x00"

# EXIF Orientation 的三种常见取值
ORIENT_NORMAL = 1
ORIENT_ROTATE_180 = 3


def is_jpeg(data: bytes) -> bool:
    return data[:2] == SOI


def has_exif(data: bytes) -> bool:
    """粗判是否已带 EXIF（JPEG 的 APP1 只可能出现在头部附近）。"""
    return EXIF_MARKER in data[:65536]


def build_exif_orientation(orientation: int = ORIENT_ROTATE_180) -> bytes:
    """手搓一段只含 Orientation 的最小 EXIF APP1，返回值含 marker 与长度。

    结构：FFE1 | len(2) | "Exif\\0\\0" | TIFF header(II,42,offset=8) | IFD0
    IFD0 只有一条 entry：tag 0x0112 (Orientation), type 3 (SHORT), count 1。
    """
    tiff = (
        b"II"                      # 小端
        + struct.pack("<H", 42)    # 42 = TIFF magic
        + struct.pack("<I", 8)     # IFD0 偏移
    )
    ifd = (
        struct.pack("<H", 1)               # 1 条记录
        + struct.pack("<H", 0x0112)        # Orientation
        + struct.pack("<H", 3)             # SHORT
        + struct.pack("<I", 1)             # count
        + struct.pack("<HH", orientation, 0)  # 值 + 2 字节 padding
        + struct.pack("<I", 0)             # 没有下一个 IFD
    )
    payload = EXIF_MARKER + tiff + ifd
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


def inject_exif_orientation(data: bytes, orientation: int = ORIENT_ROTATE_180) -> bytes:
    """在 SOI 之后插入 EXIF Orientation，不触碰图像数据本身。"""
    if not is_jpeg(data):
        raise ValueError("不是 JPEG 数据（缺少 SOI）")
    if has_exif(data):
        return data  # 已有 EXIF，不叠加，避免出现两段 APP1
    return data[:2] + build_exif_orientation(orientation) + data[2:]


def physical_rotate_180(data: bytes, quality: int = 95) -> bytes:
    """用 Pillow 真转 180°。Pillow 不可用时抛 ImportError，由调用方降级。"""
    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(data)) as img:
        rotated = img.transpose(Image.Transpose.ROTATE_180)
        out = BytesIO()
        rotated.convert("RGB").save(out, format="JPEG", quality=quality, subsampling=0)
        return out.getvalue()


def normalize(
    data: bytes,
    mode: str = "auto",
    quality: int = 95,
) -> tuple[bytes, str]:
    """统一的朝向纠偏入口，返回 (处理后的字节, 实际采用的方式)。"""
    mode = (mode or "auto").lower()
    if mode not in ("auto", "exif", "physical", "none"):
        raise ValueError(f"未知的翻转方式：{mode}")
    if mode == "none":
        return data, "none"

    if mode == "exif":
        return inject_exif_orientation(data), "exif"

    if mode == "physical":
        return physical_rotate_180(data, quality), "physical"

    # auto：无损优先
    try:
        return inject_exif_orientation(data), "exif"
    except ValueError:
        raise
    except Exception:
        return physical_rotate_180(data, quality), "physical"


def read_orientation(data: bytes) -> Optional[int]:
    """读回 EXIF Orientation，写进 sidecar 便于事后核对。"""
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(data)) as img:
            return img.getexif().get(0x0112)
    except Exception:
        return None
