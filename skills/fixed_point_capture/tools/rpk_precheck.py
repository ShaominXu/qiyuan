#!/usr/bin/env python3
"""本地预检：复刻 PrimeConsole 对技能包做的那套静态解析。

为什么要自己实现一遍：PrimeConsole 是 Electron GUI，脚本点不了它的按钮；
但它的解析规则就打包在 `resources/app.asar` 的 JS 里。这里把规则照抄过来，
于是"导入前就知道它会长成什么样"变成可复现的一步，而不是靠人肉点一次看一次。

规则来源（app.asar 内）
  * pkg.yaml 读取：`cfg/pkg.yaml` 或根目录 `pkg.yaml`；
    字段 package_name / version / description / author / robot_model
  * 原子能力：扫 *.py 文本里的 22 条调用模式 → 9 个能力 ID（不读 manifest.json！）
  * 机型：pkg.yaml 的 robot_model（q1 / t1）优先，其次由动作引用推断
  * 动作引用：源码里被引号包住的 QUADRUPED_* / BIPED_*，以及预设动作名/编号
  * 急停过滤：被引号包住的 PASSIVE_* / DAMPING_* 会被标出来（平台会警告并过滤）

用法：
    python3 tools/rpk_precheck.py            # 检查当前目录
    python3 tools/rpk_precheck.py dist/x.rpk # 检查打好的包
"""

from __future__ import annotations

import json
import os
import re
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# --- 22 条调用模式 → 9 个能力（顺序与 app.asar 里的 Fu 表一致）-------------
CAP_PATTERNS = [
    (r"\.vision\.detect\s*\(", "prime.vision.detect", "vision.detect", "视觉检测"),
    (r"\.arm\.grasp\s*\(", "prime.arm.grasp", "arm.grasp", "抓取"),
    (r"\.motion\.preset\s*\(", "prime.motion.preset", "motion.preset", "预设动作"),
    (r"\.start_motion\s*\(", "prime.motion.preset", "motion.preset", "预设动作"),
    (r"\.tts\.speak\s*\(", "prime.tts.speak", "tts.speak", "语音合成"),
    (r"\.play_tts\s*\(", "prime.tts.speak", "tts.speak", "语音合成"),
    (r"\.speak\s*\(", "prime.tts.speak", "tts.speak", "语音合成"),
    (r"\.play_emotion\s*\(", "prime.motion.emotion", "motion.emotion", "表情播放"),
    (r"\.capture_utterance\s*\(", "prime.audio.capture", "audio.capture", "语音采集"),
    (r"create_client\s*\(\s*SetMcAction\b", "prime.motion.preset", "motion.preset", "预设动作"),
    (r"create_client\s*\(\s*SetMcPresetMotion\b", "prime.motion.preset", "motion.preset", "预设动作"),
    (r"create_client\s*\(\s*PlayEmotion\b", "prime.motion.emotion", "motion.emotion", "表情播放"),
    (r"create_client\s*\(\s*PlayTts\b", "prime.tts.speak", "tts.speak", "语音合成"),
    (r"create_client\s*\(\s*PlayAudioFile\b", "prime.audio.play", "audio.play", "音频播放"),
    (r"create_client\s*\(\s*LedStripCommand\b", "prime.led.control", "led.control", "LED 灯效"),
    (r"/srv/PlayMove\b", "prime.motion.move", "motion.move", "移动"),
    (r"/srv/PlayAnimation\b", "prime.motion.preset", "motion.preset", "预设动作"),
    (r"/srv/SetMcAction\b", "prime.motion.preset", "motion.preset", "预设动作"),
    (r"/srv/SetMcPresetMotion\b", "prime.motion.preset", "motion.preset", "预设动作"),
    (r"/srv/PlayEmotion\b", "prime.motion.emotion", "motion.emotion", "表情播放"),
    (r"/srv/PlayTts\b", "prime.tts.speak", "tts.speak", "语音合成"),
    (r"/srv/PlayAudioFile\b", "prime.audio.play", "audio.play", "音频播放"),
    (r"/srv/LedStripCommand\b", "prime.led.control", "led.control", "LED 灯效"),
]

KNOWN_CAPS = {
    "vision.detect": "prime.vision.detect",
    "arm.grasp": "prime.arm.grasp",
    "motion.preset": "prime.motion.preset",
    "motion.emotion": "prime.motion.emotion",
    "motion.move": "prime.motion.move",
    "tts.speak": "prime.tts.speak",
    "audio.capture": "prime.audio.capture",
    "audio.play": "prime.audio.play",
    "led.control": "prime.led.control",
}

RE_MOTION = re.compile(r"""(['"])((?:QUADRUPED|BIPED)_[A-Z0-9_]+)\1""")
RE_ESTOP = re.compile(r"""(['"])((?:PASSIVE|DAMPING)_[A-Z0-9_]+)\1""")
RE_PRESET_NAME = re.compile(r"""\b(?:motion\.preset|start_motion)\s*\(\s*['"]([^'"]+)['"]""")
RE_PRESET_ID = re.compile(r"\bset_preset_motion\s*\(\s*(?:[^,)]*?=\s*)?(\d+)")


def parse_pkg_yaml(text: str) -> dict:
    """只解析扁平 key: value（和 app 里的 rd() 行为一致，够用）。"""
    out = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].rstrip()
        m = re.match(r"\s*([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip("'\"")
    return out


def resolve_model(pkg: dict, motion_refs: list[str]) -> tuple[str, str]:
    raw = (pkg.get("robot_model") or pkg.get("robot") or pkg.get("platform") or "").lower()
    raw = raw.replace("-", "").replace("_", "").strip()
    if raw in ("q1", "biped", "bipedrobot"):
        return "q1", "来自 pkg.yaml"
    if raw in ("t1", "quadruped", "quadrupedrobot"):
        return "t1", "来自 pkg.yaml"
    has_q = any(r.startswith("QUADRUPED_") for r in motion_refs)
    has_b = any(r.startswith("BIPED_") for r in motion_refs)
    if has_q and not has_b:
        return "t1", "由 QUADRUPED_* 动作引用推断"
    if has_b and not has_q:
        return "q1", "由 BIPED_* 动作引用推断"
    return "?", "无法确定 —— 请在 pkg.yaml 里写 robot_model: t1"


# 目录模式下只扫"会被打进包里的东西"，否则会把 tools/ 自己的正则字面量
# 当成技能里的调用（第一次跑就踩到了：precheck 扫出了 motion.move/audio.play 等幽灵能力）。
PACKAGE_INCLUDE_FILES = {"main.py", "manifest.json", "README.md"}
PACKAGE_INCLUDE_DIRS = ("src", "cfg")


def load_sources(target: str) -> tuple[dict, dict]:
    """返回 (包内文件{相对路径: bytes}, 包元信息)。target 可以是目录或 .rpk。"""
    files = {}
    if os.path.isdir(target):
        for dirpath, dirnames, filenames in os.walk(target):
            rel_dir = os.path.relpath(dirpath, target).replace(os.sep, "/")
            if rel_dir == ".":
                dirnames[:] = [d for d in dirnames if d in PACKAGE_INCLUDE_DIRS]
            else:
                dirnames[:] = []
            for fn in filenames:
                rel = os.path.relpath(os.path.join(dirpath, fn), target).replace(os.sep, "/")
                top = rel.split("/", 1)[0]
                if rel_dir == "." and rel not in PACKAGE_INCLUDE_FILES:
                    continue
                if rel_dir != "." and top not in PACKAGE_INCLUDE_DIRS:
                    continue
                with open(os.path.join(dirpath, fn), "rb") as f:
                    files[rel] = f.read()
    else:
        with zipfile.ZipFile(target) as z:
            for name in z.namelist():
                if name.endswith("/"):
                    continue
                files[name] = z.read(name)
    return files, {}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    target = argv[0] if argv else ROOT
    files, _ = load_sources(target)

    pkg_text = ""
    for key in ("cfg/pkg.yaml", "pkg.yaml"):
        if key in files:
            pkg_text = files[key].decode("utf-8", "replace")
            break
    pkg = parse_pkg_yaml(pkg_text)

    py_files = {k: v.decode("utf-8", "replace") for k, v in files.items() if k.endswith(".py")}
    all_src = "\n".join(py_files.values())

    caps = {}
    for pattern, entry, cap_id, label in CAP_PATTERNS:
        if re.search(pattern, all_src):
            caps[cap_id] = {"entry": entry, "label": label}

    motion_refs = sorted(set(RE_MOTION.findall(all_src) and [m[1] for m in RE_MOTION.findall(all_src)]))
    estop = sorted({m[1] for m in RE_ESTOP.findall(all_src)})
    preset_names = sorted(set(RE_PRESET_NAME.findall(all_src)))
    preset_ids = sorted({int(x) for x in RE_PRESET_ID.findall(all_src)})
    model, model_src = resolve_model(pkg, motion_refs)

    print("=" * 62)
    print(f"PrimeConsole 预检 · {os.path.basename(os.path.abspath(target))}")
    print("=" * 62)
    print(f"  包名     {pkg.get('package_name') or 'unknown'}")
    print(f"  版本     {pkg.get('version') or '0.0.0'}")
    print(f"  描述     {pkg.get('description') or '(空)'}")
    print(f"  作者     {pkg.get('author') or '(空)'}")
    print(f"  机型     {model}   （{model_src}）")
    print(f"  文件     {len(files)} 个，其中 .py {len(py_files)} 个")
    print()
    print(f"  原子能力（自动扫描，{len(caps)} 项）：")
    if caps:
        for cid, info in caps.items():
            print(f"    - {info['label']:<8} {cid:<16} → {info['entry']}")
    else:
        print("    （无 —— 技能里没有任何原子能力调用）")
    print()
    print(f"  动作引用 motionRefs：{len(motion_refs)} 项")
    for r in motion_refs:
        print(f"    - {r}")
    if preset_names or preset_ids:
        print(f"  预设动作：名称 {preset_names or '—'}，编号 {preset_ids or '—'}")
    if estop:
        print()
        print(f"  ⚠ 急停相关引用（平台会警告并过滤）：{', '.join(estop)}")
    print()

    problems = []
    if not pkg.get("package_name"):
        problems.append("pkg.yaml 缺 package_name（部署后 skillid 会显示 unknown）")
    if not pkg.get("version"):
        problems.append("pkg.yaml 缺 version（界面上版本会显示 0.0.0）")
    if model == "?":
        problems.append("机型未确定：pkg.yaml 里加 robot_model: t1")
    if estop:
        problems.append(f"出现急停枚举 {estop}，平台会过滤掉这些引用")
    if "main.py" not in files:
        problems.append("缺 main.py")

    if problems:
        print("  预检不通过：")
        for p in problems:
            print(f"    ✗ {p}")
        return 1
    print("  预检通过：PrimeConsole 导入后应能解析出包名/版本/机型与上述能力。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
