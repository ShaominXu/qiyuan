#!/usr/bin/env python3
"""把技能目录打成一个 .rpk（zip 容器）。

打包前做的检查，都是"PrimeConsole 不报错但会静默出错"的那几种：
  1. cfg/pkg.yaml 必须有 package_name —— 否则部署后 skillid 显示 unknown；
  2. version 必须和 manifest 一致 —— 不一致时界面上版本是旧的；
  3. 必须有 robot_model —— 否则机型显示 "?"，动作引用没法校验；
  4. manifest 里声明的能力 ID 必须在平台词表里（9 个，从 app.asar 的扫描表提取）
     —— 自造 ID 不会报错，只会静默少一项能力。

用法：
  python3 pack_rpk.py                  # 生成 dist/fixed_point_capture-<ver>.rpk
  python3 tools/rpk_precheck.py dist/*.rpk   # 再用 PrimeConsole 的规则过一遍
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {"__pycache__", ".git", "dist", "out", ".idea", ".vscode", ".selftest"}
SKIP_DIR_PREFIX = (".tmp",)  # .tmp / .tmp3 … 自检残留
SKIP_EXT = {".pyc", ".pyo", ".rpk"}
INCLUDE_TOP = ["main.py", "manifest.json", "README.md"]
INCLUDE_DIRS = ["src", "cfg"]

# 平台原子能力词表（app.asar 里的 22 条扫描模式归并后的 9 个 ID）
KNOWN_CAPABILITIES = {
    "prime.vision.detect",
    "prime.arm.grasp",
    "prime.motion.preset",
    "prime.motion.emotion",
    "prime.motion.move",
    "prime.tts.speak",
    "prime.audio.capture",
    "prime.audio.play",
    "prime.led.control",
}


def fail(msg: str) -> None:
    print(f"[x] {msg}", file=sys.stderr)
    raise SystemExit(1)


def read_pkg_yaml(path: str) -> dict:
    """只解析我们需要的扁平 key: value，不引第三方 yaml 依赖。"""
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].rstrip()
            m = re.match(r"\s*([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
            if m:
                out[m.group(1)] = m.group(2).strip().strip("'\"")
    return out


def collect() -> list[tuple[str, str]]:
    """返回 [(磁盘路径, 包内路径)]。"""
    items: list[tuple[str, str]] = []
    for name in INCLUDE_TOP:
        p = os.path.join(HERE, name)
        if os.path.isfile(p):
            items.append((p, name))
    for d in INCLUDE_DIRS:
        root = os.path.join(HERE, d)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                x for x in dirnames
                if x not in SKIP_DIRS and not x.startswith(SKIP_DIR_PREFIX)
            ]
            for fn in filenames:
                if os.path.splitext(fn)[1] in SKIP_EXT:
                    continue
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, HERE)
                items.append((full, rel))
    return items


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=os.path.join(HERE, "dist"))
    args = ap.parse_args(argv)

    manifest_path = os.path.join(HERE, "manifest.json")
    pkg_path = os.path.join(HERE, "cfg", "pkg.yaml")
    for p in (manifest_path, pkg_path, os.path.join(HERE, "main.py")):
        if not os.path.isfile(p):
            fail(f"缺少必需文件：{os.path.relpath(p, HERE)}")

    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)
    pkg = read_pkg_yaml(pkg_path)

    if not pkg.get("package_name"):
        fail("cfg/pkg.yaml 缺 package_name —— 部署后会显示 skillid unknown")
    if pkg.get("package_name") != manifest.get("id"):
        fail(f"package_name({pkg.get('package_name')}) 与 manifest.id({manifest.get('id')}) 不一致")

    pkg_ver = pkg.get("version") or pkg.get("package_version")
    if pkg_ver != manifest.get("version"):
        fail(
            f"pkg.yaml 版本({pkg_ver}) 与 manifest.version({manifest.get('version')}) "
            "不一致 —— 先对齐再打包"
        )
    if not pkg.get("robot_model"):
        fail("cfg/pkg.yaml 缺 robot_model（t1）—— 否则 PrimeConsole 里机型会显示 ?")

    unknown = [
        c.get("id") for c in manifest.get("atomic_capabilities", [])
        if c.get("id") and c["id"] not in KNOWN_CAPABILITIES
    ]
    if unknown:
        fail(f"manifest 里有平台不认识的能力 ID：{unknown}；平台词表只有 9 个")

    version = manifest.get("version", "0.0.0")
    name = f"{manifest['id']}-{version}.rpk"
    os.makedirs(args.out_dir, exist_ok=True)
    out_path = os.path.join(args.out_dir, name)

    items = collect()
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for full, rel in items:
            z.write(full, rel.replace(os.sep, "/"))

    size = os.path.getsize(out_path)
    print(f"[ok] 打包完成 {out_path}")
    print(f"     文件 {len(items)} 个，{size / 1024:.1f} KB")
    print("     下一步：python3 tools/rpk_precheck.py <rpk> 预检 → PrimeConsole 导入")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
