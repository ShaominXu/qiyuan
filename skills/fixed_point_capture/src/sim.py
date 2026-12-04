"""仿真机器人：没有 ROS2、没有真机时，用确定性假数据跑通整条链路。

它模拟的是真实链路里会咬人的三件事，而不是简单的 mock：
  1. 抓拍有 100~500ms 的时延（排程漂移能从日志里看出来）
  2. 电量会随时间下降（预算逻辑能被触发）
  3. 形态会变（双足时左目需要翻转，翻转分支能被走到）

刻意不做"永远成功"的 mock —— mock 太干净，验证结果就不算数。
"""

from __future__ import annotations

import io
import random
import time

CAMERAS = ("head_stereo_left", "head_stereo_right")


class SimFrameSource:
    """生成一张带帧号、时间戳和形态标注的 JPEG。"""

    def __init__(self, width: int = 1280, height: int = 720, seed: int = 7):
        from PIL import Image, ImageDraw  # 仅仿真需要 Pillow

        self._Image = Image
        self._ImageDraw = ImageDraw
        self.width = width
        self.height = height
        self._rng = random.Random(seed)
        self._seq = 0

    def grab(self, camera_id: str, form: str) -> tuple[bytes, dict]:
        latency = self._rng.uniform(0.10, 0.50)  # 文档给的 100~500ms
        time.sleep(min(latency, 0.02))           # 真睡满 0.5s 太慢，缩放但不抹掉
        self._seq += 1
        img = self._Image.new("RGB", (self.width, self.height), (18, 22, 30))
        d = self._ImageDraw.Draw(img)
        # 画一个方向标记：正立时 F 在左上。倒置后 F 会跑到右下，
        # 翻转有没有生效，打开图就能看出来。
        d.rectangle([40, 40, 200, 260], outline=(0, 220, 160), width=4)
        d.line([40, 40, 200, 40], fill=(0, 220, 160), width=4)
        d.line([120, 40, 120, 200], fill=(0, 220, 160), width=4)
        text = (
            f"seq={self._seq}  form={form}\n"
            f"{camera_id}\n"
            f"t={time.time():.3f}"
        )
        d.multiline_text((240, 60), text, fill=(240, 240, 240), spacing=10)
        # 忠实复现硬件毛病：双足形态下 head_stereo_left 物理倒装，
        # 相机吐出来的原始帧就是上下颠倒的。如果仿真里不这样，翻转分支
        # 就永远验证不到（"mock 太干净，结论不算数"）。
        inverted = form == "biped" and camera_id == "head_stereo_left"
        if inverted:
            img = img.transpose(self._Image.Transpose.ROTATE_180)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88)
        meta = {
            "width": self.width,
            "height": self.height,
            "exposure": self._rng.randint(80, 400),
            "gain": self._rng.randint(0, 24),
            "latency_ms": latency * 1000.0,
            "sensor_inverted": inverted,
        }
        return buf.getvalue(), meta


class SimBattery:
    """线性掉电，够触发 floor 逻辑即可。"""

    def __init__(self, start_percent: int = 78, drop_per_shot: float = 0.8):
        self.percent = float(start_percent)
        self.drop_per_shot = drop_per_shot
        self.charging = False

    def after_shot(self) -> None:
        self.percent = max(0.0, self.percent - self.drop_per_shot)

    def read(self) -> tuple[int, bool]:
        return int(round(self.percent)), self.charging


class SimRobot:
    """与 RobotBridge 同接口的仿真实现。"""

    def __init__(
        self,
        form: str = "quadruped",
        battery: SimBattery | None = None,
        voice_script: tuple[str, ...] = (),
    ):
        self.source = SimFrameSource()
        self.battery = battery or SimBattery()
        self._form = form
        self._action_value = 102 if form == "quadruped" else 300
        self._script = list(voice_script)
        self.spoken: list[str] = []

    def set_form(self, form: str) -> None:
        self._form = form
        self._action_value = 102 if form == "quadruped" else 300

    def capture(self, camera_id: str, timeout_ms: int) -> tuple[bytes | None, dict, str]:
        data, meta = self.source.grab(camera_id, self._form)
        self.battery.after_shot()
        return data, meta, ""

    def action_value(self) -> int | None:
        return self._action_value

    def battery_state(self) -> tuple[int | None, bool]:
        return self.battery.read()

    # -- 语音 -----------------------------------------------------------

    def wait_utterance(self, timeout_s: float) -> str | None:
        """按脚本依次"听到"指令，模拟人说一句话的间隔。"""
        if not self._script:
            return None
        time.sleep(min(0.4, timeout_s))
        text = self._script.pop(0)
        print(f"[sim][asr] 「{text}」")
        return text

    def voice_done(self) -> bool:
        return not self._script

    # -- 播报 -----------------------------------------------------------

    def say(self, text: str) -> None:
        self.spoken.append(text)
        print(f"[sim][tts] {text}")

    def led_strip(self, mode: int, r: int = 0, g: int = 0, b: int = 0, period: int = 0) -> bool:
        name = {0: "ALL_OFF", 17: "WHITE_ON"}.get(mode, f"MODE_{mode}")
        print(f"[sim][led] {name}")
        return True

    def play_emotion(self, ids, priority: int = 0, loop_count: int = 1) -> bool:
        loop = "∞" if loop_count <= 0 else str(loop_count)
        print(f"[sim][emo] ids={list(ids)} loop={loop}")
        return True

    def shutdown(self) -> None:
        pass
