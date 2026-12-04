#!/usr/bin/env python3
"""本机自检：不需要 ROS2、不需要真机，验证「算得对」的部分。

    python3 tools/selftest.py

覆盖：排程锚点、电量预算、形态映射、翻转判定、EXIF 注入（且不破坏 JPEG）、
会话落盘与配额。真机链路（rclpy 适配层）不在这里，它只能上机验证。
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from src import frames  # noqa: E402
from src.feedback import (  # noqa: E402
    EMO_BLANK,
    EMO_CONFIDENT,
    EMO_CONFUSED,
    EMO_JOY_MEDIUM,
    EMO_LISTENING,
    LED_ALL_OFF,
    LED_WHITE_ON,
    Feedback,
    confirm_text,
    done_text,
    fail_text,
)
from src.plan import (  # noqa: E402
    BatteryGuard,
    CapturePlan,
    PlanError,
    form_of_action,
    needs_flip,
)
from src.store import QuotaExceeded, SessionWriter, ShotRecord  # noqa: E402
from src.voice import cn_to_int, parse_shot_command  # noqa: E402

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}" + (f"  ({detail})" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL {name}" + (f"  ({detail})" if detail else ""))


def test_plan() -> None:
    print("[plan] 排程与硬约束")

    try:
        CapturePlan(interval_s=0.5, count=3, start_epoch=time.time()).validate()
        check("间隔 <1s 必须被拒", False)
    except PlanError as exc:
        check("间隔 <1s 必须被拒", "1 fps" in str(exc) or "1fps" in str(exc), str(exc)[:40])

    p = CapturePlan(interval_s=5.0, count=4, start_epoch=1000.0)
    p.validate()
    times = list(p.due_times())
    deltas = [round(b - a, 6) for a, b in zip(times, times[1:])]
    check("绝对锚点无累计漂移", all(d == 5.0 for d in deltas), f"{deltas}")
    check("跨度 = (n-1)*dt", p.duration_s == 15.0, f"{p.duration_s}")
    check("首帧 = start", times[0] == 1000.0)

    p2 = CapturePlan.from_duration(interval_s=10.0, duration_s=95.0, start_epoch=0.0)
    check("按时长折算帧数", p2.count == 10, f"95s/10s -> {p2.count} 帧")

    p3 = p.slice_from(2)
    check("中断续拍起点", p3.count == 2 and p3.due_times().__next__() == 1010.0)

    try:
        CapturePlan(interval_s=5.0, count=0, start_epoch=0).validate()
        check("帧数为 0 被拒", False)
    except PlanError:
        check("帧数为 0 被拒", True)


def test_battery() -> None:
    print("[battery] 电量闸门")
    g = BatteryGuard(floor_percent=20, idle_drain_pct_per_hour=3.0)

    ok, why = g.check(15, False, 600)
    check("低于下限即停", not ok, why)

    ok, why = g.check(80, True, 600)
    check("充电默认允许继续", ok, why)

    ok, why = g.check(22, False, 3600)
    check("预计撑不完则停", not ok, why)

    ok, why = g.check(90, False, 60)
    check("电量充足继续", ok, why)

    proj = g.projected_end_percent(50, 3600)
    check("耗电投影 50% - 3%/h = 47%", abs(proj - 47.0) < 0.01, f"{proj}")

    ok, _ = g.check(None, False, 600)
    check("BMS 未到时不误拦", ok)


def test_form() -> None:
    print("[form] 形态映射")
    cases = {
        102: "quadruped",
        101: "quadruped",
        110: "quadruped",
        200: "biped",
        202: "biped",
        300: "biped",
        303: "biped",
        1014: "biped",
        10: "quadruped",
        20: "biped",
        None: "unknown",
        999: "unknown",
    }
    for value, expect in cases.items():
        got, desc = form_of_action(value)
        check(f"action={value} -> {expect}", got == expect, f"得到 {got} / {desc}")

    check("双足+左目 需翻正", needs_flip("head_stereo_left", "biped"))
    check("四足+左目 不需翻正", not needs_flip("head_stereo_left", "quadruped"))
    check("右目不受影响", not needs_flip("head_stereo_right", "biped"))
    check("形态未知时不贸然翻", not needs_flip("head_stereo_left", "unknown"))


def _make_jpeg(w=64, h=48) -> bytes:
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (w, h), (30, 60, 90)).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_frames() -> None:
    print("[frames] 翻转")
    raw = _make_jpeg()
    check("输入是 JPEG", frames.is_jpeg(raw))
    check("原始无 EXIF", not frames.has_exif(raw))

    fixed = frames.inject_exif_orientation(raw)
    check("注入后变大", len(fixed) > len(raw), f"{len(raw)} -> {len(fixed)}")
    check("Orientation == 3", frames.read_orientation(fixed) == 3,
          f"{frames.read_orientation(fixed)}")

    # 关键：注入 EXIF 后图像本体必须还能解码，且尺寸不变（没有重新编码）
    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(fixed)) as img:
        check("注入后仍可解码", img.size == (64, 48), f"{img.size}")

    again = frames.inject_exif_orientation(fixed)
    check("重复注入不叠加", again == fixed)

    out, mode = frames.normalize(raw, "auto")
    check("auto 走无损 EXIF", mode == "exif", mode)

    out, mode = frames.normalize(raw, "physical")
    with Image.open(BytesIO(out)) as img:
        check("physical 重编码后仍可解码", mode == "physical" and img.size == (64, 48))

    out, mode = frames.normalize(raw, "none")
    check("none 原样返回", mode == "none" and out == raw)


def test_store() -> None:
    print("[store] 落盘与配额")
    # 注意：不要用 tempfile.mkdtemp —— 它在 Windows 上会建出一个连 icacls 都读不到的
    # 目录（受限 ACL），事后删不掉，会留下垃圾。用固定路径 + 自己清理更稳。
    tmp = os.path.join(os.path.dirname(HERE), ".selftest", f"store_{int(time.time() * 1000)}")
    os.makedirs(tmp, exist_ok=True)
    try:
        w = SessionWriter(tmp, tag="selftest", params={"interval_s": 2.0})
        check("会话目录已建立", os.path.isdir(w.frames_dir))
        check("session.json 已写出", os.path.isfile(os.path.join(w.dir, "session.json")))

        jpg = _make_jpeg()
        path = w.save_frame(1, time.time(), jpg)
        check("帧文件命名 5 位序号", os.path.basename(path).startswith("00001_"), os.path.basename(path))

        w.record(ShotRecord(
            seq=1, plan_epoch=0.0, shot_epoch=1.0, drift_ms=12.5, latency_ms=210.0,
            path=path, bytes=len(jpg), width=64, height=48, exposure=120, gain=3,
            battery=77, form="quadruped", flip="none",
        ))
        check("shots.jsonl 有一行",
              len(open(os.path.join(w.dir, "shots.jsonl"), encoding="utf-8").readlines()) == 1)

        try:
            w.check_quota(0.0001)
            check("超配额抛异常", False)
        except QuotaExceeded:
            check("超配额抛异常", True)

        d = w.close("completed", {"frames_ok": 1})
        check("frames.csv 已写出", os.path.isfile(os.path.join(d, "frames.csv")))
        import json

        st = json.load(open(os.path.join(d, "session.json"), encoding="utf-8"))
        check("session 状态已回写", st["state"] == "completed" and st["summary"]["frames_ok"] == 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_voice() -> None:
    print("[voice] 语音指令解析")

    for text, want in [("十", 10), ("十二", 12), ("二十", 20), ("二十三", 23),
                       ("两", 2), ("一百", 100), ("一千", 1000), ("5", 5)]:
        got = cn_to_int(text)
        check(f"数字 {text} = {want}", got == want, f"得到 {got}")

    # (语句, 期望张数, 期望间隔, 期望时长)
    cases = [
        ("拍一张", 1, None, None),
        ("拍三张", 3, None, None),
        ("帮我拍五张照片", 5, None, None),
        ("再来两张", 2, None, None),
        ("我要拍照", 1, None, None),
        ("拍", 1, None, None),
        ("连拍", 3, None, None),
        ("每隔五秒拍一张", 1, 5.0, None),
        ("每10秒拍3张", 3, 10.0, None),
        ("拍二十张", 20, None, None),
        ("拍十二张", 12, None, None),
        ("拍两三张", 3, None, None),
        ("拍十分钟", None, None, 600.0),
        ("拍３张", 3, None, None),          # 全角数字
        ("连拍五张", 5, None, None),
        ("麻烦你帮我拍四张，谢谢", 4, None, None),
    ]
    for text, cnt, interval, dur in cases:
        intent = parse_shot_command(text)
        ok = intent is not None and intent.count == cnt \
            and intent.interval_s == interval and intent.duration_s == dur
        detail = "None" if intent is None else \
            f"count={intent.count} interval={intent.interval_s} dur={intent.duration_s}"
        check(f"「{text}」", ok, detail)

    # 上限截断
    intent = parse_shot_command("拍一千张")
    check("张数超限被截断到 50", intent is not None and intent.count == 50
          and intent.clamped, f"{intent}")

    # 非拍摄语句必须放过
    for text in ("今天天气怎么样", "这首歌叫什么", "这张不好看", "" , "  "):
        check(f"「{text}」不是拍摄指令", parse_shot_command(text) is None)


class _FakeRobot:
    """只记录调用，用来验证反馈顺序与开关。"""

    def __init__(self, boom: bool = False):
        self.calls: list[tuple] = []
        self.boom = boom

    def say(self, text):
        if self.boom:
            raise RuntimeError("tts down")
        self.calls.append(("say", text))

    def play_emotion(self, ids, priority=0, loop_count=1):
        if self.boom:
            raise RuntimeError("emotion down")
        self.calls.append(("emo", tuple(ids), loop_count))

    def led_strip(self, mode, r=0, g=0, b=0, period=0):
        if self.boom:
            raise RuntimeError("led down")
        self.calls.append(("led", mode))


def test_feedback() -> None:
    print("[feedback] 文案与通道编排")

    check("确认语带上了理解结果", confirm_text("3 张") == "好，3 张", confirm_text("3 张"))
    check("单张收尾不报数", done_text(1) == "拍好了", done_text(1))
    check("多张收尾报数", done_text(3) == "拍好了，3 张", done_text(3))
    check("零张是失败话术", "没拍成" in done_text(0), done_text(0))
    check("部分失败报残余", "只剩" not in fail_text(2) and "2" in fail_text(2), fail_text(2))

    r = _FakeRobot()
    fb = Feedback(r, flash_ms=100)
    fb.confirm("3 张")
    check("确认：先表情后播报",
          r.calls[0] == ("emo", (EMO_CONFIDENT,), 1) and r.calls[1] == ("say", "好，3 张"),
          str(r.calls))

    r.calls.clear()
    fb.flash_start()
    check("闪光：点亮白灯", r.calls == [("led", LED_WHITE_ON)], str(r.calls))
    fb.flash_stop()
    check("闪光：熄灭", r.calls[-1] == ("led", LED_ALL_OFF), str(r.calls))

    r.calls.clear()
    fb.done(2)
    check("收尾：中等喜悦 + 报数",
          ("emo", (EMO_JOY_MEDIUM,), 1) in r.calls and ("say", "拍好了，2 张") in r.calls,
          str(r.calls))

    r.calls.clear()
    fb.done(0)
    check("失败：困惑 + 解释",
          ("emo", (EMO_CONFUSED,), 1) in r.calls and any(
              c[0] == "say" and "没拍成" in c[1] for c in r.calls),
          str(r.calls))

    r.calls.clear()
    fb.listening()
    check("待命：聆听态且无限循环",
          r.calls == [("emo", (EMO_LISTENING,), 0)], str(r.calls))

    r.calls.clear()
    fb.idle()
    check("退出：收掉聆听态", ("emo", (EMO_BLANK,), 1) in r.calls, str(r.calls))

    # 三个开关
    r.calls.clear()
    off = Feedback(r, tts=False, emotion=False, flash=False, confirm_tts=False)
    off.confirm("1 张"); off.done(1); off.flash_start(); off.flash_stop(); off.listening()
    check("全部关掉后一个调用都不发", r.calls == [], str(r.calls))

    # 容错：通道全挂也不能抛
    boom = Feedback(_FakeRobot(boom=True))
    try:
        boom.confirm("1 张"); boom.done(1); boom.flash_start(); boom.flash_stop()
        boom.listening(); boom.idle(); boom.reject_interval()
        check("通道异常被吞掉，不中断拍摄", True)
    except Exception as exc:
        check("通道异常被吞掉，不中断拍摄", False, repr(exc))


def main() -> int:
    print("==")
    test_plan()
    test_battery()
    test_form()
    test_frames()
    test_voice()
    test_feedback()
    test_store()
    print("==")
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
