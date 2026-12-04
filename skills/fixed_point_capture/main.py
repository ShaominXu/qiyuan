#!/usr/bin/env python3
"""定点拍摄 (fixed_point_capture) — 语音说拍几张，就拍几张。

默认只拍一张。带 --voice 时先听指令，从这句话里读出张数/间隔/时长再拍：
    「拍一张」「拍三张」「再来两张」「每隔五秒拍一张」「连拍」「拍十分钟」

一次运行 = 一个会话目录：语音连续下几条指令，照片都落在同一个会话里，
shots.jsonl 每行都记着"这句话触发的那一张"，事后能还原全过程。

设计原则：
  * 零运动风险：只读形态、只抓帧，不下发任何动作/速度指令。
  * 时间戳驱动：状态全由 monotonic/wall clock 决定，不用周期定时器做一次性任务。
  * 纯 Python 可测：排程/预算/语音解析/落盘都不依赖 ROS2，--sim 在 Windows 上能跑。

用法：
  python3 main.py                                  # 拍一张（默认）
  python3 main.py --voice                          # 听指令决定张数
  python3 main.py --sim --voice --sim-say "拍三张;每隔2秒拍两张"
  python3 main.py --interval 30 --duration 2h      # 显式延时拍摄
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src import frames  # noqa: E402
from src.feedback import Feedback  # noqa: E402
from src.plan import (  # noqa: E402
    DEFAULT_TIMEOUT_MS,
    BatteryGuard,
    CapturePlan,
    PlanError,
    form_of_action,
    needs_flip,
)
from src.store import QuotaExceeded, SessionWriter, ShotRecord  # noqa: E402
from src.voice import ShotIntent, parse_shot_command  # noqa: E402

SKILL_ID = "fixed_point_capture"
SKILL_VERSION = "0.3.0"

# 语音模式下单张拍摄的默认等待：确认语（"好，一张"）念完再按快门，
# 否则用户还没听到"好"就咔嚓了，不知道刚才那张是什么时候拍的。
VOICE_SINGLE_DELAY_S = 1.5

DEFAULT_OUT_ROBOT = "/robot/userdata/sd/fixed_point_capture"
DEFAULT_OUT_SIM = os.path.join(os.getcwd(), "out")

# 形态每 N 帧查一次即可：GetMcAction 也是一次服务往返，
# 每帧都查会把 1 fps 的预算吃掉一半。
FORM_REFRESH_EVERY = 10


# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------


def parse_seconds(text: str) -> float:
    """支持 5 / 5s / 2m / 1.5h 这几种写法。"""
    text = str(text).strip()
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([smh]?)", text, re.I)
    if not m:
        raise argparse.ArgumentTypeError(f"无法解析时间：{text!r}（示例：30、90s、10m、2h）")
    value = float(m.group(1))
    unit = m.group(2).lower()
    return value * {"": 1, "s": 1, "m": 60, "h": 3600}[unit]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=SKILL_ID,
        description="定点拍摄：默认拍一张；--voice 时按语音里的张数/间隔拍。",
    )
    # -- 拍多少 ------------------------------------------------------
    p.add_argument("--count", type=int, default=None, help="张数（默认 1）")
    p.add_argument("--duration", type=parse_seconds, default=None,
                   help="拍摄时长（延时模式用），如 30m/2h")
    p.add_argument("--interval", type=parse_seconds, default=10.0,
                   help="多张时的间隔，>=1s（受 1fps 限制），支持 30s/5m")
    p.add_argument("--delay", type=parse_seconds, default=0.0,
                   help="按下快门前等待，给用户摆姿势的时间（语音单张默认 1.5s）")

    # -- 反馈 --------------------------------------------------------
    p.add_argument("--no-flash", action="store_true", help="关掉快门闪光（LED）")
    p.add_argument("--flash-ms", type=int, default=100,
                   help="快门闪光持续时间，默认 100ms（闪光会覆盖当前灯效，介意就 --no-flash）")
    p.add_argument("--no-emotion", action="store_true", help="关掉表情播放")

    # -- 相机 --------------------------------------------------------
    p.add_argument("--camera", default="head_stereo_left",
                   choices=("head_stereo_left", "head_stereo_right"))
    p.add_argument("--timeout-ms", type=int, default=DEFAULT_TIMEOUT_MS)
    p.add_argument("--rotate", default="auto", choices=("auto", "exif", "physical", "none"),
                   help="双足左目倒置的纠偏方式（auto=无损 EXIF 优先）")

    # -- 语音 --------------------------------------------------------
    p.add_argument("--voice", action="store_true", help="监听语音指令决定拍几张")
    p.add_argument("--voice-timeout", type=parse_seconds, default=30.0,
                   help="单次等待语音的超时，超时后继续等（默认 30s）")
    p.add_argument("--voice-cooldown", type=parse_seconds, default=2.0,
                   help="两条指令之间的最小间隔，防重复触发")
    p.add_argument("--voice-once", action="store_true", help="执行一条指令后退出")
    p.add_argument("--wake-word", default="", help="只响应包含该词（如「小启」）的指令")
    p.add_argument("--sim-say", default="",
                   help="仿真用：分号分隔的假语音指令，如 '拍三张;拍一张'")
    p.add_argument("--no-confirm", action="store_true", help="语音模式下不播报确认语")

    # -- 闸门 --------------------------------------------------------
    p.add_argument("--min-battery", type=int, default=20, help="电量下限百分数")
    p.add_argument("--drain-pct-per-hour", type=float, default=3.0)
    p.add_argument("--max-total-mb", type=float, default=2048.0, help="单会话体积上限")
    p.add_argument("--est-kb-per-frame", type=float, default=400.0)

    # -- 运行方式 ----------------------------------------------------
    p.add_argument("--out", default=None, help="素材根目录（每次运行建一个会话子目录）")
    p.add_argument("--tag", default="", help="会话目录后缀")
    p.add_argument("--sim", action="store_true", help="仿真：不连真机，生成假帧")
    p.add_argument("--sim-form", default="quadruped", choices=("quadruped", "biped"))
    p.add_argument("--no-tts", action="store_true", help="关闭语音播报")
    p.add_argument("--dry-run", action="store_true", help="只打印计划，不拍")
    p.add_argument("--quiet", action="store_true")
    return p


# ---------------------------------------------------------------------------
# 计划
# ---------------------------------------------------------------------------


def effective_delay(args, count: int) -> float:
    """实际等待时间：用户显式给了就用他的；语音拍单张时默认等确认语说完。"""
    if args.delay > 0:
        return args.delay
    if args.voice and count == 1:
        return VOICE_SINGLE_DELAY_S
    return 0.0


def resolve_cli_plan(args) -> CapturePlan:
    """没有 --voice 时，按命令行参数决定拍几张。默认一张。"""
    count = 1 if args.count is None and args.duration is None else None
    start = time.time() + effective_delay(args, count or 1)
    if args.duration is not None:
        plan = CapturePlan.from_duration(
            interval_s=args.interval, duration_s=args.duration,
            start_epoch=start, est_kb_per_frame=args.est_kb_per_frame,
        )
    else:
        plan = CapturePlan(
            interval_s=args.interval,
            count=1 if args.count is None else int(args.count),
            start_epoch=start,
            est_kb_per_frame=args.est_kb_per_frame,
        )
    plan.validate()
    return plan


def plan_from_intent(intent: ShotIntent, args) -> CapturePlan:
    """把一句语音翻译成一张拍摄计划。"""
    interval = intent.interval_s if intent.interval_s else args.interval
    count = intent.count or 1
    start = time.time() + effective_delay(args, count)
    if intent.duration_s and not intent.count:
        return CapturePlan.from_duration(
            interval_s=interval, duration_s=intent.duration_s,
            start_epoch=start, est_kb_per_frame=args.est_kb_per_frame,
        )
    plan = CapturePlan(
        interval_s=interval,
        count=count,
        start_epoch=start,
        est_kb_per_frame=args.est_kb_per_frame,
    )
    plan.validate()
    return plan


def print_plan(plan: CapturePlan, args, out_root: str, battery: int | None = None) -> None:
    end = plan.start_epoch + plan.duration_s
    mode = "单张" if plan.count == 1 else f"{plan.count} 张 / 每 {plan.interval_s:g}s"
    wait = effective_delay(args, plan.count)
    print("── 定点拍摄 · 计划 ─────────────────────────────")
    print(f"  技能版本   {SKILL_ID} v{SKILL_VERSION}")
    print(f"  拍摄       {mode}" + (f"   首拍前等待 {wait:g}s" if wait else ""))
    print(f"  相机       {args.camera}  (超时 {args.timeout_ms} ms)")
    print(f"  反馈       语音{'关' if args.no_tts else '开'}"
          f" / 表情{'关' if args.no_emotion else '开'}"
          f" / 快门闪光{'关' if args.no_flash else f'{args.flash_ms}ms'}")
    if plan.count > 1:
        print(f"  起止       {time.strftime('%H:%M:%S', time.localtime(plan.start_epoch))}"
              f" → {time.strftime('%H:%M:%S', time.localtime(end))}"
              f"（跨度 {plan.duration_s:.0f}s）")
    print(f"  预计体积   {plan.est_total_mb:.1f} MB (上限 {args.max_total_mb:g} MB)")
    print(f"  翻正方式   {args.rotate}（仅双足形态下的 head_stereo_left 触发）")
    print(f"  落盘       {out_root}")
    if battery is not None:
        guard = BatteryGuard(args.min_battery, args.drain_pct_per_hour)
        projected = guard.projected_end_percent(battery, plan.duration_s)
        print(f"  电量       {battery}% → 预计结束 {projected:.0f}%"
              f"（下限 {args.min_battery}%）")
    print("────────────────────────────────────────────────")


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------


def new_writer(args, out_root: str) -> SessionWriter:
    params = {
        "skill": SKILL_ID,
        "version": SKILL_VERSION,
        "camera": args.camera,
        "default_interval_s": args.interval,
        "rotate": args.rotate,
        "timeout_ms": args.timeout_ms,
        "min_battery": args.min_battery,
        "delay_s": args.delay,
        "voice": bool(args.voice),
        "sim": bool(args.sim),
    }
    return SessionWriter(out_root, tag=args.tag, params=params)


# ---------------------------------------------------------------------------
# 拍一轮
# ---------------------------------------------------------------------------


def shoot(
    robot,
    args,
    writer: SessionWriter,
    plan: CapturePlan,
    guard: BatteryGuard,
    feedback: Feedback,
    seq_start: int = 0,
    command: str = "",
) -> dict:
    """执行一张计划并写进已有会话，返回本轮结果（不关闭会话）。"""
    ok = failed = 0
    drift: list[float] = []
    latencies: list[float] = []
    cached_form, cached_value = "unknown", None
    seq = seq_start
    last_path = ""
    stop = {"reason": "", "interrupted": False}

    def _on_signal(signum, _frame):
        stop["interrupted"] = True
        print(f"\n[信号] 收到 {signal.Signals(signum).name}，拍完当前帧后收尾")

    old_handlers = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            old_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            pass

    try:
        # 计划时刻是墙钟（epoch），等待用单调钟（monotonic）。先算出"计划开始那一刻
        # 对应的单调钟读数"，之后全部在单调钟上算 —— 既避免系统对时跳变推走排程，
        # 又能让 --delay（计划开始在未来）真的等住。
        # 修复记录：之前锚点直接取 time.monotonic()，等于把首帧时刻钉在"进入函数时"，
        # 于是 --delay 被静默吞掉（drift 出现 -1.4s 这种负值就是这个 bug 的指纹）。
        t0_wall = plan.start_epoch
        t0_mono = time.monotonic() + (plan.start_epoch - time.time())

        for i, due in enumerate(plan.due_times()):
            target = t0_mono + (due - t0_wall)
            while True:
                remain = target - time.monotonic()
                if remain <= 0 or stop["interrupted"]:
                    break
                time.sleep(min(0.2, remain))
            if stop["interrupted"]:
                stop["reason"] = "interrupted"
                break

            try:
                writer.check_quota(args.max_total_mb)
            except QuotaExceeded as exc:
                stop["reason"] = str(exc)
                break

            percent, charging = robot.battery_state()
            can_go, why = guard.check(percent, charging, plan.duration_s - i * plan.interval_s)
            if not can_go:
                stop["reason"] = why
                break

            if i % FORM_REFRESH_EVERY == 0 or cached_value is None:
                cached_value = robot.action_value()
                cached_form, _desc = form_of_action(cached_value)

            # 快门闪光：亮起 → 抓帧 → 熄灭。灯在曝光期间是亮的（暗房间里反而
            # 帮上忙），但总亮时间不短于 flash_ms，否则一闪而过看不出来。
            # 注意这里**不**在抓帧前 sleep，避免把排程漂移推大。
            flash_t0 = time.monotonic()
            feedback.flash_start()
            try:
                data, meta, err = robot.capture(args.camera, args.timeout_ms)
            finally:
                feedback.flash_stop()
            remain = args.flash_ms / 1000.0 - (time.monotonic() - flash_t0)
            if remain > 0:
                time.sleep(remain)

            shot_epoch = time.time()
            seq += 1

            if data is None:
                failed += 1
                writer.record(ShotRecord(
                    seq=seq, plan_epoch=due, shot_epoch=shot_epoch,
                    drift_ms=(time.monotonic() - target) * 1000.0, latency_ms=0.0,
                    path="", bytes=0, ok=False, error=err,
                    form=cached_form, battery=percent, charging=charging,
                    extra={"command": command} if command else {},
                ))
                if not args.quiet:
                    print(f"[{seq:02d}] 抓拍失败：{err}")
                continue

            flip = "none"
            if needs_flip(args.camera, cached_form):
                try:
                    data, flip = frames.normalize(data, args.rotate)
                except Exception as exc:  # 翻不正也不能丢帧
                    flip = f"none({exc})"

            path = writer.save_frame(seq, shot_epoch, data)
            last_path = path
            lat = float(meta.get("latency_ms", 0.0))
            latencies.append(lat)
            d = (shot_epoch - due) * 1000.0
            drift.append(d)
            ok += 1
            writer.record(ShotRecord(
                seq=seq, plan_epoch=due, shot_epoch=shot_epoch, drift_ms=d,
                latency_ms=lat, path=path, bytes=len(data), ok=True,
                camera_id=args.camera, form=cached_form, flip=flip,
                width=int(meta.get("width", 0)), height=int(meta.get("height", 0)),
                exposure=int(meta.get("exposure", 0)), gain=int(meta.get("gain", 0)),
                battery=percent, charging=charging,
                extra={"command": command} if command else {},
            ))
            if not args.quiet:
                label = f"[{seq:02d}]"
                if plan.count > 1:
                    label += f" ({i + 1}/{plan.count})"
                print(
                    f"{label} "
                    f"{time.strftime('%H:%M:%S', time.localtime(shot_epoch))} "
                    f"{meta.get('width')}x{meta.get('height')} exp={meta.get('exposure')} "
                    f"drift={d:+.0f}ms lat={lat:.0f}ms "
                    f"batt={'-' if percent is None else str(percent) + '%'}"
                    f"{'⚡' if charging else ''} {cached_form} flip={flip}"
                )
    finally:
        for sig, h in old_handlers.items():
            try:
                signal.signal(sig, h)
            except (ValueError, OSError):
                pass

    if plan.count == 1 and ok and not args.quiet:
        print(f"  已保存     {last_path}")

    return {
        "ok": ok,
        "failed": failed,
        "taken": seq,
        "stop": stop["reason"] or "completed",
        "last_path": last_path,
        "drift_avg_ms": round(sum(drift) / len(drift), 1) if drift else None,
        "drift_max_ms": round(max(drift), 1) if drift else None,
        "latency_avg_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
        "planned": plan.count,
    }


def print_round(result: dict, writer: SessionWriter, show_ffmpeg_hint: bool) -> None:
    if result["planned"] == 1 and not result["failed"]:
        return
    print("── 收尾 ───────────────────────────────────────")
    print(f"  停止原因   {result['stop']}")
    print(f"  成功/失败  {result['ok']} / {result['failed']}（计划 {result['planned']}）")
    if result["drift_avg_ms"] is not None:
        print(f"  排程漂移   平均 {result['drift_avg_ms']:+.0f}ms / "
              f"最大 {result['drift_max_ms']:+.0f}ms")
    print(f"  体积       {writer.bytes_written / 1048576:.2f} MB")
    print(f"  会话目录   {writer.dir}")
    if show_ffmpeg_hint:
        print("  合成提示   ffmpeg -framerate 30 -pattern_type glob "
              f"-i '{writer.dir}/frames/*.jpg' -c:v libx264 -pix_fmt yuv420p out.mp4")
    print("────────────────────────────────────────────────")


# ---------------------------------------------------------------------------
# 语音循环
# ---------------------------------------------------------------------------


def voice_loop(
    robot, args, writer: SessionWriter, guard: BatteryGuard, feedback: Feedback
) -> int:
    print("听得见。说「拍一张」「拍三张」「每隔五秒拍一张」……")
    last_cmd = 0.0
    last_text = ""
    rounds = 0
    seq = 0
    total_ok = total_failed = 0
    stop = "completed"
    feedback.listening()  # 屏幕进聆听态：用户一眼看出它在等指令

    while True:
        if robot.voice_done():
            if args.sim:
                print("[voice] 仿真脚本已播完，退出")
            break

        text = robot.wait_utterance(args.voice_timeout)
        if text is None:
            if robot.voice_done():
                break
            continue  # 没听到，继续等

        if args.wake_word and args.wake_word not in text:
            if not args.quiet:
                print(f"[voice] 未含唤醒词「{args.wake_word}」，忽略：{text}")
            continue

        intent = parse_shot_command(text)
        if intent is None:
            if not args.quiet:
                print(f"[voice] 不是拍摄指令，忽略：{text}")
            continue

        # 冷却只挡"同一句话的重复识别"，不挡用户连续换着说法下指令。
        now = time.monotonic()
        if text == last_text and now - last_cmd < args.voice_cooldown:
            if not args.quiet:
                print(f"[voice] 冷却中（{args.voice_cooldown:g}s），忽略重复指令：{text}")
            continue
        last_cmd, last_text = now, text

        print(f"[voice] 「{text}」 → {intent.describe()}"
              + (f"（{intent.note}）" if intent.note else ""))
        feedback.confirm(intent.describe())

        try:
            plan = plan_from_intent(intent, args)
        except PlanError as exc:
            print(f"[voice] 这条指令拍不了：{exc}")
            feedback.reject_interval()
            feedback.listening()
            continue

        result = shoot(robot, args, writer, plan, guard, feedback,
                       seq_start=seq, command=text)
        seq = result["taken"]
        total_ok += result["ok"]
        total_failed += result["failed"]
        rounds += 1
        print_round(result, writer, show_ffmpeg_hint=False)

        feedback.done(result["ok"], result["failed"])
        if result["stop"] == "completed":
            feedback.listening()  # 回到待命，继续等下一条

        if result["stop"] != "completed":
            stop = result["stop"]
            break
        if args.voice_once:
            break

    feedback.idle()

    writer.close(stop, {
        "stop_reason": stop,
        "commands": rounds,
        "frames_ok": total_ok,
        "frames_failed": total_failed,
        "bytes": writer.bytes_written,
        "elapsed_s": round(time.time() - writer.started_epoch, 1),
    })
    print(f"本轮共 {rounds} 条指令，{total_ok} 张 → {writer.dir}")
    return 0 if total_ok else 5


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def build_robot(args):
    if args.sim:
        from src.sim import SimRobot

        script = tuple(
            s.strip() for s in re.split(r"[;；|]", args.sim_say or "") if s.strip()
        )
        return SimRobot(form=args.sim_form, voice_script=script)

    from src.robot import RobotBridge

    return RobotBridge(enable_tts=not args.no_tts)


def run(argv=None) -> int:
    args = build_parser().parse_args(argv)
    out_root = args.out or (DEFAULT_OUT_SIM if args.sim else DEFAULT_OUT_ROBOT)

    if args.voice and (args.count is not None or args.duration is not None):
        print("[提示] --voice 模式下张数由语音决定，忽略 --count/--duration")

    # ---- dry-run：不连机器人 ----
    if args.dry_run:
        if args.voice and args.sim_say:
            for text in re.split(r"[;；|]", args.sim_say):
                text = text.strip()
                if not text:
                    continue
                intent = parse_shot_command(text)
                if intent is None:
                    print(f"「{text}」→ 不是拍摄指令")
                    continue
                plan = plan_from_intent(intent, args)
                print(f"「{text}」→ {intent.describe()}")
                print_plan(plan, args, out_root)
        else:
            plan = resolve_cli_plan(args)
            print_plan(plan, args, out_root)
            print("(dry-run：未连接机器人，未写入任何文件)")
        return 0

    try:
        robot = build_robot(args)
    except Exception as exc:
        print(f"[错误] 初始化取帧源失败：{exc}", file=sys.stderr)
        return 3

    guard = BatteryGuard(args.min_battery, args.drain_pct_per_hour)
    # 反馈通道：语音 / 表情 / 快门闪光。任何一条挂了都不影响拍摄本身。
    feedback = Feedback(
        robot,
        tts=not args.no_tts,
        emotion=not args.no_emotion,
        flash=not args.no_flash,
        flash_ms=args.flash_ms,
        confirm_tts=not args.no_confirm,
    )
    writer = None
    try:
        if hasattr(robot, "pump"):
            robot.pump(0.5)
        battery = robot.battery_state()[0]

        if not args.voice:
            try:
                plan = resolve_cli_plan(args)
            except PlanError as exc:
                print(f"[错误] {exc}", file=sys.stderr)
                return 2
            print_plan(plan, args, out_root, battery)
            writer = new_writer(args, out_root)
            result = shoot(robot, args, writer, plan, guard, feedback)
            writer.close(result["stop"], {
                "stop_reason": result["stop"],
                "commands": 0,
                "frames_ok": result["ok"],
                "frames_failed": result["failed"],
                "planned": result["planned"],
                "drift_avg_ms": result["drift_avg_ms"],
                "latency_avg_ms": result["latency_avg_ms"],
                "bytes": writer.bytes_written,
                "elapsed_s": round(time.time() - writer.started_epoch, 1),
            })
            print_round(result, writer, show_ffmpeg_hint=result["planned"] > 1)
            feedback.done(result["ok"], result["failed"])
            feedback.idle()
            return 0 if result["ok"] else 4

        if battery is not None:
            can_go, why = guard.check(battery, False, 0)
            print(f"[voice] {why}")
        writer = new_writer(args, out_root)
        return voice_loop(robot, args, writer, guard, feedback)
    finally:
        try:
            robot.shutdown()
        except Exception:
            pass


def main() -> int:
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
