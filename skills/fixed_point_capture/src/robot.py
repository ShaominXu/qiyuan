"""ROS2 适配层。

只做一件事：把 aimdk_msgs 的接口包成同步函数，让上层的排程逻辑保持
纯 Python、可测。所有 rclpy 依赖都在这里，import 时不做任何事。

接口清单（全部来自《接口说明》，勿凭记忆改动）：
  /aima/hal/camera/CaptureJpegImage   srv  CaptureJpegImage
  /aimdk_5Fmsgs/srv/GetMcAction       srv  GetMcAction
  /aima/hal/bms/state                 topic Bms          (BestEffort, 1Hz)
  /aimdk_5Fmsgs/srv/PlayTts           srv  PlayTts       (可选播报)
"""

from __future__ import annotations

import time
from typing import Optional

SVC_CAPTURE = "/aima/hal/camera/CaptureJpegImage"
SVC_GET_ACTION = "/aimdk_5Fmsgs/srv/GetMcAction"
SVC_PLAY_TTS = "/aimdk_5Fmsgs/srv/PlayTts"
SVC_LED = "/aimdk_5Fmsgs/srv/LedStripCommand"
SVC_EMOTION = "/aimdk_5Fmsgs/srv/PlayEmotion"
TOPIC_BMS = "/aima/hal/bms/state"
TOPIC_ASR = "/aima/agent/asr_result"

SERVICE_WAIT_S = 15.0
# 抓帧不能按普通服务算超时：官方 get_jpg.py 用 max(16s, timeout_ms+1s)，
# 因为服务端可能要等一帧新画面才返回。给 3 秒会把它误判成失败。
MIN_CAPTURE_CALL_S = 16.0
CALL_TIMEOUT_S = 3.0
FEEDBACK_TIMEOUT_S = 0.8  # 灯/表情是"锦上添花"，等不到就算了，不能拖慢快门
RETRY = 3
RETRY_BACKOFF_S = 0.2


class BridgeError(RuntimeError):
    pass


class RobotBridge:
    def __init__(self, enable_tts: bool = True, node_name: str = "fixed_point_capture"):
        try:
            import rclpy
            from rclpy.node import Node
        except ImportError as exc:  # pragma: no cover - 只在没装 ROS2 时触发
            raise BridgeError(
                "找不到 rclpy。真机/仿真环境请先 `source /opt/ros/humble/setup.bash` "
                "和 `source <sdk>/install/setup.bash`；本机自检请改用 --sim。"
            ) from exc

        try:
            from aimdk_msgs.msg import AsrResult, Bms
            self._has_asr = True
        except ImportError:
            # 部分固件的 aimdk_msgs 没有 AsrResult（语音流走其它消息），
            # 但非语音抓拍不应该被这个可选功能拖垮。
            from aimdk_msgs.msg import Bms
            AsrResult = None  # type: ignore[assignment]
            self._has_asr = False
        from aimdk_msgs.srv import (
            CaptureJpegImage,
            GetMcAction,
            LedStripCommand,
            PlayEmotion,
            PlayTts,
        )

        self._rclpy = rclpy
        self._Bms = Bms
        self._enable_tts = enable_tts

        rclpy.init()
        self.node = Node(node_name)
        log = self.node.get_logger()

        # 长连接：文档明确要求不要反复创建销毁 Client（首次调用会匹配滞后）
        self._cli_capture = self.node.create_client(CaptureJpegImage, SVC_CAPTURE)
        self._cli_action = self.node.create_client(GetMcAction, SVC_GET_ACTION)
        self._cli_tts = (
            self.node.create_client(PlayTts, SVC_PLAY_TTS) if enable_tts else None
        )
        self._cli_led = self.node.create_client(LedStripCommand, SVC_LED)
        self._cli_emo = self.node.create_client(PlayEmotion, SVC_EMOTION)

        # QoS 必须和官方示例一致：BMS 与 ASR 都用 qos_profile_sensor_data
        # （BestEffort / depth 5）。QoS 不兼容不会报错，只会静默收不到数据 ——
        # 这一条是拿 SDK 自带的 get_bms_state.py / get_asr_result.py 对出来的。
        from rclpy.qos import qos_profile_sensor_data

        self._battery: Optional[int] = None
        self._charging = False
        self._sub_bms = self.node.create_subscription(
            Bms, TOPIC_BMS, self._on_bms, qos_profile_sensor_data
        )

        # 语音：只收 is_final=True 的终态识别结果，按 event_id 去重。
        # AsrResult 是 agent 层的输出，技能订阅它即可拿到"用户说了什么"。
        from collections import deque

        self._asr = deque(maxlen=8)
        self._asr_seen: set[str] = set()
        if self._has_asr:
            self._sub_asr = self.node.create_subscription(
                AsrResult, TOPIC_ASR, self._on_asr, qos_profile_sensor_data
            )
        else:
            self._sub_asr = None

        ready = False
        for _ in range(2):
            if self._cli_capture.wait_for_service(timeout_sec=SERVICE_WAIT_S):
                ready = True
                break
        if not ready:
            raise BridgeError(f"{SVC_CAPTURE} 不可用：确认机器人处于开发者模式、SDK 已 source")
        time.sleep(RETRY_BACKOFF_S)  # 匹配滞后：建连后立刻发会丢第一帧
        log.info(f"capture service ready: {SVC_CAPTURE}")

    # -- 订阅 -----------------------------------------------------------

    def _on_bms(self, msg) -> None:
        self._battery = int(msg.remaining_capacity_percentage)
        self._charging = bool(msg.status & 0x01)  # bit0: 充电标志

    def _on_asr(self, msg) -> None:
        if not getattr(msg, "is_final", True):
            return  # 中间结果会重复，只认终态
        eid = getattr(msg, "event_id", "") or ""
        if eid and eid in self._asr_seen:
            return
        if eid:
            self._asr_seen.add(eid)
            if len(self._asr_seen) > 256:
                self._asr_seen.clear()
        text = (getattr(msg, "text", "") or "").strip()
        if text:
            self._asr.append(text)

    def wait_utterance(self, timeout_s: float) -> Optional[str]:
        """阻塞等一句识别结果；超时返回 None。"""
        deadline = time.monotonic() + max(0.1, timeout_s)
        while time.monotonic() < deadline:
            if self._asr:
                return self._asr.popleft()
            try:
                self._rclpy.spin_once(self.node, timeout_sec=0.2)
            except Exception:
                return None
        return None

    def voice_done(self) -> bool:
        """真机上语音流不会"结束"，只有仿真会耗尽脚本。"""
        # 该固件没有 AsrResult 消息时，语音模式无从监听，直接按"已结束"退出，
        # 避免 --voice 空转。
        return not self._has_asr

    def pump(self, timeout_s: float = 0.0) -> None:
        """在两次抓拍之间把订阅队列排空，让电量是新鲜的。"""
        try:
            self._rclpy.spin_once(self.node, timeout_sec=timeout_s)
        except Exception:
            pass

    # -- 抓拍 -----------------------------------------------------------

    def capture(self, camera_id: str, timeout_ms: int) -> tuple[Optional[bytes], dict, str]:
        from aimdk_msgs.msg import CommonRequest, CommonState
        from aimdk_msgs.srv import CaptureJpegImage

        req = CaptureJpegImage.Request()
        req.request = CommonRequest()
        req.request.header.stamp = self.node.get_clock().now().to_msg()
        req.camera_id = camera_id
        req.timeout_ms = int(timeout_ms)

        # 服务端可能要等一帧新画面，超时要按 timeout_ms 放宽（对齐官方示例）
        call_timeout = max(MIN_CAPTURE_CALL_S, timeout_ms / 1000.0 + 1.0)

        started = time.monotonic()
        last_err = "未知错误"
        for attempt in range(1, RETRY + 1):
            future = self._cli_capture.call_async(req)
            try:
                self._rclpy.spin_until_future_complete(
                    self.node, future, timeout_sec=call_timeout
                )
            except Exception as exc:
                last_err = f"调用异常：{exc}"
                continue
            if not future.done() or future.result() is None:
                last_err = f"第 {attempt} 次调用超时（{call_timeout:.0f}s）"
                time.sleep(RETRY_BACKOFF_S)
                continue

            resp = future.result()
            code = int(resp.response.header.code)
            status = int(resp.response.status.value)
            # 官方判定是「两者都失败才算失败」：code 或 status 任一成功即可
            if code != 0 and status != CommonState.SUCCESS:
                last_err = (
                    f"code={code} status={status} {resp.response.message}".strip()
                )
                time.sleep(RETRY_BACKOFF_S)
                continue

            data = bytes(resp.jpeg.image.data)
            if not data:
                last_err = "返回了空图像"
                time.sleep(RETRY_BACKOFF_S)
                continue

            meta = {
                "width": int(resp.jpeg.width),
                "height": int(resp.jpeg.height),
                "exposure": int(resp.jpeg.exposure),
                "gain": int(resp.jpeg.gain),
                "latency_ms": (time.monotonic() - started) * 1000.0,
            }
            return data, meta, ""
        return None, {}, last_err

    # -- 形态 -----------------------------------------------------------

    def action_value(self) -> Optional[int]:
        from aimdk_msgs.msg import CommonRequest
        from aimdk_msgs.srv import GetMcAction

        req = GetMcAction.Request()
        req.request = CommonRequest()
        req.request.header.stamp = self.node.get_clock().now().to_msg()
        future = self._cli_action.call_async(req)
        try:
            self._rclpy.spin_until_future_complete(
                self.node, future, timeout_sec=CALL_TIMEOUT_S
            )
        except Exception:
            return None
        if not future.done() or future.result() is None:
            return None
        return int(future.result().info.current_action.value)

    # -- 电量 -----------------------------------------------------------

    def battery_state(self) -> tuple[Optional[int], bool]:
        self.pump(0.05)
        return self._battery, self._charging

    # -- 播报 -----------------------------------------------------------

    def say(self, text: str) -> None:
        if not self._enable_tts or self._cli_tts is None:
            return
        try:
            if not self._cli_tts.wait_for_service(timeout_sec=1.0):
                return
            from aimdk_msgs.srv import PlayTts

            req = PlayTts.Request()
            req.header.stamp = self.node.get_clock().now().to_msg()
            req.tts_req.text = text
            req.tts_req.priority_level.value = 6
            req.tts_req.domain = "fixed_point_capture"
            req.tts_req.is_interrupted = True
            future = self._cli_tts.call_async(req)
            self._rclpy.spin_until_future_complete(self.node, future, timeout_sec=2.0)
        except Exception:
            pass  # 播报失败不影响拍摄

    # -- 灯带与表情（反馈通道，失败一律吞掉）----------------------------

    def led_strip(self, mode: int, r: int = 0, g: int = 0, b: int = 0, period: int = 0) -> bool:
        """设置整机灯效。快门闪光靠它：LED_WHITE_ON 亮、LED_ALL_OFF 灭。

        注意：这会覆盖机器人当前的灯效状态（比如充电/低电量提示），
        所以只在快门那一瞬间闪一下立刻关，别长时间占用。
        """
        try:
            from aimdk_msgs.msg import CommonRequest
            from aimdk_msgs.srv import LedStripCommand

            if not self._cli_led.wait_for_service(timeout_sec=FEEDBACK_TIMEOUT_S):
                return False
            req = LedStripCommand.Request()
            req.request = CommonRequest()
            req.request.header.stamp = self.node.get_clock().now().to_msg()
            req.led_strip_mode = int(mode)
            req.r, req.g, req.b = int(r), int(g), int(b)
            req.period = int(period)
            future = self._cli_led.call_async(req)
            self._rclpy.spin_until_future_complete(
                self.node, future, timeout_sec=FEEDBACK_TIMEOUT_S
            )
            return future.done() and future.result() is not None
        except Exception:
            return False

    def play_emotion(self, ids, priority: int = 0, loop_count: int = 1) -> bool:
        """播放内置表情。type 必须显式给 "emotion"，否则服务解析阶段直接 FAILURE。"""
        try:
            from aimdk_msgs.msg import CommonRequest
            from aimdk_msgs.srv import PlayEmotion

            if not self._cli_emo.wait_for_service(timeout_sec=FEEDBACK_TIMEOUT_S):
                return False
            req = PlayEmotion.Request()
            req.header = CommonRequest()
            req.header.header.stamp = self.node.get_clock().now().to_msg()
            req.type = "emotion"
            req.emotion_ids = [int(i) for i in ids]
            req.file_paths = []
            req.priority = int(priority)
            req.loop_count = int(loop_count)
            future = self._cli_emo.call_async(req)
            self._rclpy.spin_until_future_complete(
                self.node, future, timeout_sec=FEEDBACK_TIMEOUT_S
            )
            return future.done() and future.result() is not None
        except Exception:
            return False

    def shutdown(self) -> None:
        try:
            self.node.destroy_node()
        finally:
            try:
                self._rclpy.shutdown()
            except Exception:
                pass
