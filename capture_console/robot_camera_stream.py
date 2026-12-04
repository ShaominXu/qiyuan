#!/usr/bin/env python3
"""机载取流脚本：同时抓左/右目，按长度前缀协议写 stdout。

协议（每帧）：
  [1B tag: 0x4C='L' / 0x52='R'][4B big-endian 长度][JPEG bytes]

走 CaptureJpegImage（拍照同一服务、支持多客户端），不依赖机载 RTSP，
因此不受 RTSP 单客户端限制。帧率受服务限制，建议 <=1fps 每路。
"""
from __future__ import annotations

import argparse
import struct
import sys
import time

import rclpy
from rclpy.node import Node

from aimdk_msgs.msg import CommonRequest, CommonState
from aimdk_msgs.srv import CaptureJpegImage

SVC_CAPTURE = "/aima/hal/camera/CaptureJpegImage"
CAMERAS = {
    "head_stereo_left": b"L",
    "head_stereo_right": b"R",
}


def capture_once(node, cli, camera_id: str, timeout_ms: int):
    req = CaptureJpegImage.Request()
    req.request = CommonRequest()
    req.request.header.stamp = node.get_clock().now().to_msg()
    req.camera_id = camera_id
    req.timeout_ms = int(timeout_ms)

    future = cli.call_async(req)
    rclpy.spin_until_future_complete(
        node, future, timeout_sec=max(16.0, timeout_ms / 1000.0 + 1.0)
    )
    if not future.done() or future.result() is None:
        return None
    resp = future.result()
    code = int(resp.response.header.code)
    status = int(resp.response.status.value)
    if code != 0 and status != CommonState.SUCCESS:
        return None
    data = bytes(resp.jpeg.image.data)
    return data or None


def main() -> int:
    parser = argparse.ArgumentParser(description="机载双目取流")
    parser.add_argument("--cameras", nargs="+",
                        default=["head_stereo_left", "head_stereo_right"],
                        choices=list(CAMERAS))
    parser.add_argument("--fps", type=float, default=1.0,
                        help="每路帧率（两路交替抓取）")
    parser.add_argument("--timeout-ms", type=int, default=1000)
    args = parser.parse_args()

    cameras = [c for c in args.cameras if c in CAMERAS]
    if not cameras:
        print("[camera_stream] 没有可用摄像头", file=sys.stderr, flush=True)
        return 2

    rclpy.init()
    node = Node("camera_stream")
    cli = node.create_client(CaptureJpegImage, SVC_CAPTURE)
    if not cli.wait_for_service(timeout_sec=20.0):
        print(f"[camera_stream] {SVC_CAPTURE} 不可用", file=sys.stderr, flush=True)
        return 3
    time.sleep(0.2)

    period = 1.0 / max(0.2, args.fps)
    out = sys.stdout.buffer
    try:
        while True:
            for camera in cameras:
                started = time.monotonic()
                data = capture_once(node, cli, camera, args.timeout_ms)
                if data:
                    out.write(CAMERAS[camera])
                    out.write(struct.pack(">I", len(data)))
                    out.write(data)
                    out.flush()
                rest = period - (time.monotonic() - started)
                if rest > 0:
                    time.sleep(rest)
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        try:
            node.destroy_node()
        finally:
            try:
                rclpy.shutdown()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
