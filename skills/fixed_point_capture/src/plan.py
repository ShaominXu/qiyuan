"""排程、电量与形态判定。

这一层刻意不 import rclpy：所有需要被"算对"的东西都在这里，
可以在任何机器上（包括没有 ROS2 的 Windows）跑自检。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Iterator, Optional

# ---------------------------------------------------------------------------
# 硬约束（来自《接口说明》2.3.2.1 视觉采集管理）
#
# CaptureJpegImage 是触发式 Service Call，不是 Topic 流，必须等上一帧返回
# 才能发下一帧；全链路时延 100~500 ms，官方建议取帧频率 1 fps，更快会超时。
# 想要更高帧率只能走 RTSP（rtsp://<IP>:2554/live_<camera_id>），那属于录像，
# 不是本技能的职责。
# ---------------------------------------------------------------------------
MIN_INTERVAL_S = 1.0
DEFAULT_TIMEOUT_MS = 1000

# 常见分辨率下单帧 JPEG 约 50 KB ~ 1.5 MB，取中位数做预算估计。
DEFAULT_EST_KB_PER_FRAME = 400.0


class PlanError(ValueError):
    """参数不合法的计划。main 会把它翻译成 exit code 2。"""


@dataclass(frozen=True)
class CapturePlan:
    """一张拍摄计划：从 start_epoch 起，每 interval_s 拍一帧，共 count 帧。"""

    interval_s: float
    count: int
    start_epoch: float
    est_kb_per_frame: float = DEFAULT_EST_KB_PER_FRAME

    def validate(self) -> None:
        if self.count <= 0:
            raise PlanError("帧数必须为正数")
        if self.count > 1 and self.interval_s < MIN_INTERVAL_S:
            raise PlanError(
                f"拍摄间隔 {self.interval_s:g}s 低于取帧下限 {MIN_INTERVAL_S:g}s。"
                "CaptureJpegImage 超过 1 fps 会响应超时；需要连续画面请改用 RTSP 视频流。"
            )
        if self.est_kb_per_frame <= 0:
            raise PlanError("单帧大小估计必须为正数")

    @property
    def duration_s(self) -> float:
        """首帧到末帧的跨度（不是录屏时长）。"""
        return (self.count - 1) * self.interval_s

    @property
    def est_total_mb(self) -> float:
        return self.count * self.est_kb_per_frame / 1024.0

    def due_times(self) -> Iterator[float]:
        """按绝对锚点给出每一帧的计划时刻。

        用 t0 + i*dt 而不是 last + dt：抓拍本身要花 100~500 ms，
        后者会把误差一路累加，10 分钟的延时会漂出好几秒。
        """
        for i in range(self.count):
            yield self.start_epoch + i * self.interval_s

    def slice_from(self, index: int) -> "CapturePlan":
        """从第 index 帧开始的新计划，用于中断后续拍。"""
        index = max(0, min(index, self.count))
        return CapturePlan(
            interval_s=self.interval_s,
            count=self.count - index,
            start_epoch=self.start_epoch + index * self.interval_s,
            est_kb_per_frame=self.est_kb_per_frame,
        )

    @classmethod
    def from_duration(
        cls,
        interval_s: float,
        duration_s: float,
        start_epoch: Optional[float] = None,
        est_kb_per_frame: float = DEFAULT_EST_KB_PER_FRAME,
    ) -> "CapturePlan":
        if duration_s <= 0:
            raise PlanError("拍摄时长必须为正数")
        count = max(1, int(math.floor(duration_s / interval_s)) + 1)
        return cls(
            interval_s=interval_s,
            count=count,
            start_epoch=time.time() if start_epoch is None else start_epoch,
            est_kb_per_frame=est_kb_per_frame,
        )


# ---------------------------------------------------------------------------
# 电量
# ---------------------------------------------------------------------------


@dataclass
class BatteryGuard:
    """电量闸门：只做"该不该继续"的判断，不碰硬件。

    抓拍本身几乎不耗电，真正耗电的是机器人站着待机。所以预算模型是
    「时长 × 待机功耗」，而不是「帧数 × 单帧功耗」。
    """

    floor_percent: int = 20
    idle_drain_pct_per_hour: float = 3.0
    allow_charging: bool = True

    def projected_end_percent(self, percent: Optional[int], remaining_s: float) -> Optional[float]:
        if percent is None:
            return None
        return percent - self.idle_drain_pct_per_hour * (remaining_s / 3600.0)

    def check(self, percent: Optional[int], charging: bool, remaining_s: float) -> tuple[bool, str]:
        """返回 (能否继续, 原因)。percent 为 None 表示还没收到 BMS 数据。"""
        if percent is None:
            return True, "BMS 数据尚未到达，暂不拦截"
        if charging and not self.allow_charging:
            return False, f"正在充电（{percent}%），按配置停止"
        if percent <= self.floor_percent:
            return False, f"电量 {percent}% 已到下限 {self.floor_percent}%，收尾"
        projected = self.projected_end_percent(percent, remaining_s)
        if projected is not None and projected <= self.floor_percent:
            return False, (
                f"电量 {percent}%，按 {self.idle_drain_pct_per_hour:g}%/h 待机估算"
                f"结束时只剩 {projected:.0f}%（低于下限 {self.floor_percent}%），收尾"
            )
        return True, f"电量 {percent}%，预计结束时 {projected:.0f}%"


# ---------------------------------------------------------------------------
# 形态
# ---------------------------------------------------------------------------

# McAction 枚举分段（aimdk_msgs/msg/McAction.msg）
_QUAD_RANGE = range(100, 200)
_BIPED_RANGES = (range(200, 300), range(300, 310), range(1001, 1100))
_FORM_NAMES = {
    1: ("quadruped", "被动模式"),
    2: ("quadruped", "阻尼模式"),
    3: ("quadruped", "四足躺下"),
    10: ("quadruped", "四足→双足 变形中"),
    11: ("quadruped", "四足→双足 旋转变形中"),
    12: ("quadruped", "四足→双足 前空翻中"),
    20: ("biped", "双足→四足 变形中"),
    21: ("biped", "双足→四足 旋转变形中"),
    22: ("biped", "双足→四足 前空翻中"),
}


def form_of_action(action_value: Optional[int]) -> tuple[str, str]:
    """把 GetMcAction 的 current_action.value 翻译成 (形态, 人话)。

    形态只有两个值可用：quadruped / biped。变形过程中的值归到"出发形态"，
    因为画面翻转与否取决于相机物理朝向，而变形中它是渐变的——这时候
    拍出来的帧本来就要人工筛，归到出发形态只是给个可解释的默认。
    """
    if action_value is None:
        return "unknown", "未取到当前动作"
    if action_value in _FORM_NAMES:
        return _FORM_NAMES[action_value]
    for r in _BIPED_RANGES:
        if action_value in r:
            return "biped", "双足形态"
    if action_value in _QUAD_RANGE:
        return "quadruped", "四足形态"
    return "unknown", f"未归类的动作值 {action_value}"


# ---------------------------------------------------------------------------
# 翻转
# ---------------------------------------------------------------------------


def needs_flip(camera_id: str, form: str) -> bool:
    """双足人形态下，头部双目左目 head_stereo_left 的画面上下颠倒。

    这条来自《接口说明》"获取相机视频流服务"：官方 get_video_stream 示例
    没做形态判断，录出来是倒的。我们在这里统一收口，不让它漏到后面。
    """
    return camera_id == "head_stereo_left" and form == "biped"
