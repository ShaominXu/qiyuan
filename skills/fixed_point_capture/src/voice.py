"""语音指令解析：从一句中文里读出"拍几张、隔多久、拍多久"。

刻意做成纯函数：不订阅、不播报、不碰 ROS2。这样一句话能不能被正确理解，
可以在本机用几十条语料秒验，而不是上真机试。

设计取舍：
  * 数字优先认阿拉伯数字，其次中文数字（一/二/两/二十三/十）。
  * 「张」是最强的意图信号——"两张"这种省略句在对话里很常见（用户回答
    "拍几张？"），所以只出现 数字+张 也算拍摄指令。代价是"这张不好看"
    会被误判，用 --wake-word 或整句校验挡。
  * 解析不出数量但句子里有拍摄动词 → 按 1 张处理（单张是默认诉求）。
  * 数量上限 50 张：语音里说"拍一千张"多半是玩笑或误识别，截断并回报。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

MAX_COUNT = 50
MAX_DURATION_S = 6 * 3600

_NUM = r"(\d+|[零〇一二三四五六七八九十两俩百千]+)"

# 「每隔5秒」「每10秒」「隔两秒」——interval
_PAT_INTERVAL = re.compile(rf"每\s*(?:隔)?\s*{_NUM}\s*(秒钟|秒|分钟|分钟钟|分)")
# 「拍10分钟」「录3分钟」——duration（在 interval 之后才看）
_PAT_DURATION = re.compile(rf"{_NUM}\s*(分钟|分|秒钟|秒)")
# 「三张」「两张照片」「五下」
_PAT_COUNT = re.compile(rf"{_NUM}\s*(张|幅|张照片|下|次|组)")

# 去掉称呼与语气词，避免它们干扰数字解析（注意别删到数字里的字）
_FILLERS = [
    "麻烦你", "麻烦", "帮我", "给我", "帮我拍", "请帮", "请", "你可以", "能不能", "能",
    "小启", "启元", "你好", "好的", "嗯", "对", "那个", "再", "来",
]
_VERB_PAT = re.compile(r"拍|照|摄|连拍|抓拍|定格")
_BURST_WORDS = ("连拍", "连拍几张", "多拍几张", "多来几张")

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "俩": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_UNIT_TIME = {"秒": 1, "秒钟": 1, "分": 60, "分钟": 60, "分钟钟": 60}


@dataclass(frozen=True)
class ShotIntent:
    """一句话读出来的拍摄意图。"""

    count: Optional[int] = None
    interval_s: Optional[float] = None
    duration_s: Optional[float] = None
    text: str = ""
    clamped: bool = False
    note: str = ""

    def describe(self) -> str:
        if self.duration_s and not self.count:
            base = f"拍 {self.duration_s / 60:g} 分钟"
            if self.interval_s:
                base += f"，每 {self.interval_s:g} 秒一张"
            return base
        if self.count:
            parts = [f"{self.count} 张"]
            if self.interval_s:
                parts.append(f"每 {self.interval_s:g} 秒一张")
            return "，".join(parts)
        return "1 张"


def cn_to_int(token: str) -> Optional[int]:
    """中文/阿拉伯数字转整数，只处理 0~999（够用了）。"""
    token = token.strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)

    # 纯中文
    for unit_char, unit_val in (("千", 1000), ("百", 100)):
        if unit_char in token:
            head, _, tail = token.partition(unit_char)
            h = cn_to_int(head) if head else 1
            rest = cn_to_int(tail) if tail else 0
            return None if h is None or rest is None else h * unit_val + rest

    if "十" in token:
        head, _, tail = token.partition("十")
        h = 1 if head == "" else _CN_DIGITS.get(head)
        t = 0 if tail == "" else _CN_DIGITS.get(tail)
        if h is None or t is None:
            return None
        return h * 10 + t

    if len(token) == 1 and token in _CN_DIGITS:
        return _CN_DIGITS[token]

    # 「一二三」这类连读，按末位处理（"两位数"之外不常见）
    vals = [_CN_DIGITS.get(ch) for ch in token]
    if vals and all(v is not None for v in vals):
        return vals[-1]
    return None


def _strip_fillers(text: str) -> str:
    out = text
    for f in _FILLERS:
        out = out.replace(f, "")
    return out


def normalize(text: str) -> str:
    """全角转半角、去标点、压空白。"""
    out = []
    for ch in text or "":
        code = ord(ch)
        if code == 0x3000:
            out.append(" ")
        elif 0xFF01 <= code <= 0xFF5E:  # 全角 ASCII
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    s = "".join(out)
    s = re.sub(r"[，。！？、,.!?；;：:\"'“”‘’（）()【】\s]+", "", s)
    return s


def parse_shot_command(text: str) -> Optional[ShotIntent]:
    """解析一句语音。不是拍摄指令时返回 None。"""
    raw = text or ""
    s = _strip_fillers(normalize(raw))
    if not s:
        return None

    has_verb = bool(_VERB_PAT.search(s))
    count: Optional[int] = None
    interval_s: Optional[float] = None
    duration_s: Optional[float] = None
    clamped = False
    notes: list[str] = []

    # 1) 间隔：每隔N秒 / 每N分钟
    m = _PAT_INTERVAL.search(s)
    if m:
        n = cn_to_int(m.group(1))
        if n is not None and n > 0:
            interval_s = float(n * _UNIT_TIME.get(m.group(2), 1))
            s = s[: m.start()] + s[m.end():]

    # 2) 时长：拍N分钟（间隔已挖掉，避免"每5分钟"被当成时长）
    m = _PAT_DURATION.search(s)
    if m:
        n = cn_to_int(m.group(1))
        if n is not None and n > 0:
            duration_s = float(n * _UNIT_TIME.get(m.group(2), 1))
            if duration_s > MAX_DURATION_S:
                duration_s = float(MAX_DURATION_S)
                clamped = True
                notes.append("时长已截到 6 小时")
            s = s[: m.start()] + s[m.end():]

    # 3) 张数
    m = _PAT_COUNT.search(s)
    if m:
        n = cn_to_int(m.group(1))
        if n is not None and n > 0:
            count = n
            if count > MAX_COUNT:
                count = MAX_COUNT
                clamped = True
                notes.append(f"张数已截到 {MAX_COUNT}")
            s = s[: m.start()] + s[m.end():]

    # 4) 「连拍」但没给数字 → 3 张
    if count is None and any(w in raw for w in _BURST_WORDS):
        count = 3
        notes.append("连拍未给张数，按 3 张")

    # 5) 什么都没解析出来，但有拍摄动词 → 单张
    if count is None and interval_s is None and duration_s is None:
        if has_verb:
            count = 1
        else:
            return None

    # 6) 只有间隔没有张数（"每5秒拍一张"里"一张"已被吃掉）→ 补 1
    if count is None and duration_s is None:
        count = 1

    return ShotIntent(
        count=count,
        interval_s=interval_s,
        duration_s=duration_s,
        text=raw,
        clamped=clamped,
        note="；".join(notes),
    )
