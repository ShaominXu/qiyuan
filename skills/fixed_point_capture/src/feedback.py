"""反馈编排：说什么、什么表情、闪不闪灯。

为什么单独一层：拍照这件事用户"看不见"，全靠三个通道告诉我他发生了什么——
说完话有没有听见（语音+表情）、什么时候按下快门（LED 闪）、拍没拍成（语音+表情）。
这三个通道的顺序错了，体验会比"什么反馈都没有"更糟（比如话还没说完就咔嚓）。

设计约束：
  * 反馈永远不能阻塞或拖垮拍摄。任何一个通道失败，都必须吞掉继续拍。
  * 文案是纯函数，可单测；真机通道通过 duck-typed 的 robot 对象注入，
    所以自检里可以用一个只记录调用的假机器人验证顺序。
  * 表情 ID 全部来自《接口说明》"T1机型 Emotion 枚举列表"，不是猜的。
"""

from __future__ import annotations

from typing import Optional

# T1 Emotion 枚举（《接口说明》2.2.2.1）
EMO_CALM_1 = 10        # 平静-1
EMO_BLANK = 13         # 空表情
EMO_EYES_CLOSED = 15   # 闭眼
EMO_JOY_MEDIUM = 18    # 中等喜悦
EMO_JOY_HIGH = 19      # 非常喜悦
EMO_CONFUSED = 130     # 困惑
EMO_CONFIDENT = 240    # 自信
EMO_LISTENING = 250    # 聆听态
EMO_SPEAKING = 270     # 说话态

# LED 模式（LedStripCommand.srv）
LED_ALL_OFF = 0
LED_WHITE_ON = 17


# ---------------------------------------------------------------------------
# 文案（纯函数，可单测）
# ---------------------------------------------------------------------------


def confirm_text(desc: str) -> str:
    """「好，3 张」——把理解结果念回去，用户能立刻发现理解错了。"""
    desc = (desc or "").strip()
    return f"好，{desc}" if desc else "好"


def done_text(count: int) -> str:
    if count <= 0:
        return "没拍成，相机没给画面"
    if count == 1:
        return "拍好了"
    return f"拍好了，{count} 张"


def fail_text(partial: int = 0) -> str:
    if partial:
        return f"只拍成 {partial} 张，剩下的没拍成"
    return "没拍成，相机没给画面"


def too_fast_text() -> str:
    return "这个间隔太短了，最快一秒钟一张"


# ---------------------------------------------------------------------------
# 编排
# ---------------------------------------------------------------------------


class Feedback:
    """三个通道的编排器。robot 只要有 say/play_emotion/led_strip 就能用。"""

    def __init__(
        self,
        robot,
        tts: bool = True,
        emotion: bool = True,
        flash: bool = True,
        flash_ms: int = 100,
        confirm_tts: bool = True,
        log=print,
    ):
        self.robot = robot
        self.tts = tts
        self.emotion_on = emotion
        self.flash_on = flash
        self.flash_ms = max(40, int(flash_ms))
        self.confirm_tts = confirm_tts
        self.log = log
        self._flashing = False

    # -- 各通道（全部吞异常）--------------------------------------------

    def say(self, text: str) -> None:
        if not self.tts or not text:
            return
        try:
            self.robot.say(text)
        except Exception:
            pass

    def emotion(self, emo_id: int, loop_count: int = 1) -> None:
        if not self.emotion_on:
            return
        try:
            self.robot.play_emotion([emo_id], priority=0, loop_count=loop_count)
        except Exception:
            pass

    def flash_start(self) -> None:
        """快门闪光：点亮白灯，等曝光完再关。"""
        if not self.flash_on:
            return
        try:
            self.robot.led_strip(LED_WHITE_ON)
            self._flashing = True
        except Exception:
            self._flashing = False

    def flash_stop(self) -> None:
        if not self._flashing:
            return
        try:
            self.robot.led_strip(LED_ALL_OFF)
        except Exception:
            pass
        finally:
            self._flashing = False

    # -- 语义动作 -------------------------------------------------------

    def listening(self) -> None:
        """待机听指令：屏幕进聆听态（无限循环），用户一眼能看出它在等你说。"""
        self.emotion(EMO_LISTENING, loop_count=0)

    def confirm(self, desc: str) -> None:
        self.emotion(EMO_CONFIDENT, loop_count=1)
        if self.confirm_tts:
            self.say(confirm_text(desc))

    def done(self, count: int, failed: int = 0) -> None:
        if count > 0:
            self.emotion(EMO_JOY_MEDIUM)
            self.say(done_text(count))
        else:
            self.emotion(EMO_CONFUSED)
            self.say(fail_text(failed))

    def failed(self, partial: int = 0) -> None:
        self.emotion(EMO_CONFUSED)
        self.say(fail_text(partial))

    def reject_interval(self) -> None:
        self.emotion(EMO_CONFUSED)
        self.say(too_fast_text())

    def idle(self) -> None:
        """退出时把聆听态收掉，别留一个一直"在听"的表情。"""
        self.flash_stop()
        self.emotion(EMO_BLANK)
