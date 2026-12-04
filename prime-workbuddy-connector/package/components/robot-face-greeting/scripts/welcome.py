"""Editable, age-specific welcome fragments with local nonrepeating selection."""
import hashlib
import itertools
import json
import random
import string
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGE_GROUPS = ('child', 'young', 'adult', 'older', 'unknown', 'multiple')
PARTS = ('openings', 'welcomes', 'endings')
LOCAL_TIMEZONE = timezone(timedelta(hours=8))


def load_greetings():
    value = json.loads((ROOT / 'assets' / 'greetings.json').read_text(encoding='utf-8'))
    if value.get('schema_version') != 2 or not isinstance(value.get('groups'), dict):
        raise ValueError('欢迎词配置格式无效，请使用按年龄分组的话术片段')
    name = value.get('robot_name')
    if not isinstance(name, str) or not 1 <= len(name) <= 20 or any(ord(c) < 32 for c in name):
        raise ValueError('机器人名称应为 1–20 字的单行文本')
    for group in AGE_GROUPS:
        block = value['groups'].get(group)
        if not isinstance(block, dict):
            raise ValueError(f'缺少年龄分组：{group}')
        for part in PARTS:
            items = block.get(part)
            if not isinstance(items, list) or not 1 <= len(items) <= 12:
                raise ValueError(f'{group}/{part} 应包含 1–12 条话术片段')
            for text in items:
                if not isinstance(text, str) or not text.strip() or len(text) > 80 or any(ord(c) < 32 for c in text):
                    raise ValueError(f'{group}/{part} 的片段应为 1–80 字的单行文本')
                try:
                    for _, field, spec, conversion in string.Formatter().parse(text):
                        if field is not None and (field not in {'robot_name', 'time_greeting'} or spec or conversion):
                            raise ValueError('仅支持 {robot_name} 和 {time_greeting} 占位符')
                except ValueError as error:
                    raise ValueError(f'{group}/{part} 的占位符无效：{error}') from error
        longest = sum(max(len(text.format(robot_name=name, time_greeting='早上好')) for text in block[part]) for part in PARTS)
        if longest > 160:
            raise ValueError(f'{group} 的完整欢迎词过长，请缩短片段，保持总长不超过 160 字')
    return value


def time_greeting(now=None):
    hour = (now or datetime.now(LOCAL_TIMEZONE)).astimezone(LOCAL_TIMEZONE).hour
    if 6 <= hour < 11:
        return '早上好'
    if 11 <= hour < 14:
        return '中午好'
    if 14 <= hour < 18:
        return '下午好'
    if 18 <= hour < 24:
        return '晚上好'
    return '你好'


def welcome_variants(group, config=None, now=None):
    if group not in AGE_GROUPS:
        raise ValueError('年龄分组无效')
    config = config or load_greetings()
    values = {'robot_name': config['robot_name'], 'time_greeting': time_greeting(now)}
    block = config['groups'][group]
    return list(dict.fromkeys(''.join(parts).format(**values)
                             for parts in itertools.product(*(block[part] for part in PARTS))))


class WelcomePicker:
    def __init__(self, history_path=None, rng=None):
        self.path = Path(history_path) if history_path else None
        self.rng = rng or random.SystemRandom()
        self.history = {'groups': {}, 'last_text': ''}
        if self.path and self.path.is_file():
            try:
                value = json.loads(self.path.read_text(encoding='utf-8'))
                if isinstance(value, dict) and isinstance(value.get('groups'), dict) and isinstance(value.get('last_text'), str):
                    self.history = value
            except (OSError, ValueError):
                pass

    def choose(self, group, config=None, now=None):
        candidates = welcome_variants(group, config, now)
        signature = hashlib.sha256(json.dumps(candidates, ensure_ascii=False).encode()).hexdigest()
        saved = self.history['groups'].get(group, {})
        remaining = saved.get('remaining', []) if isinstance(saved, dict) and saved.get('signature') == signature else []
        if not isinstance(remaining, list):
            remaining = []
        remaining = list(dict.fromkeys(text for text in remaining if text in candidates))
        if not remaining:
            remaining = list(candidates)
        options = [text for text in remaining if text != self.history['last_text']]
        if not options:
            options = [text for text in candidates if text != self.history['last_text']] or remaining
        text = self.rng.choice(options)
        if text in remaining:
            remaining.remove(text)
        self.history['groups'][group] = {'signature': signature, 'remaining': remaining}
        self.history['last_text'] = text
        if self.path:
            self.path.parent.mkdir(exist_ok=True, parents=True)
            temporary = self.path.with_name(self.path.name + '.' + uuid.uuid4().hex + '.tmp')
            try:
                temporary.write_text(json.dumps(self.history, ensure_ascii=False), encoding='utf-8')
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)
        return text


def greeting_text(group, picker=None):
    return (picker or WelcomePicker()).choose(group)
