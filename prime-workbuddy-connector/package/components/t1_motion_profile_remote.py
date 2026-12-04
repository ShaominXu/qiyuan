"""Read the active T1 transition rules; never infer them from a version label."""
import json
from pathlib import Path
import re


def inspect_profile(mc_root=Path('/robot/software/mc/bin')):
    import yaml
    mc_root = mc_root.resolve()
    runtime = yaml.safe_load((mc_root / 'cfg/mc_T1.yaml.dump').read_text())['MotionControlModule']
    name = runtime['robot_name']
    if not isinstance(name, str) or not re.fullmatch(r'qd1_t\d+d\d+', name):
        raise ValueError('活动 MC 机型不是可识别的 T1')
    if Path(runtime['env_path']).resolve() != mc_root or runtime['config_path'] != './cfg/robot':
        raise ValueError('活动 MC 配置目录不匹配')
    model = mc_root / 'cfg/robot' / name
    rules_path = model / 'action_ruler.yaml'
    if not rules_path.resolve().is_relative_to(model.resolve()) or rules_path.stat().st_size > 1_000_000:
        raise ValueError('活动 MC 切换规则路径或大小异常')
    rules = yaml.safe_load(rules_path.read_text())['action_rules']
    if not isinstance(rules, dict):
        raise ValueError('活动 MC 切换规则格式异常')
    transitions = {}
    for source, rule in rules.items():
        if not isinstance(source, str) or not isinstance(rule, dict):
            raise ValueError('活动 MC 动作规则格式异常')
        targets = rule.get('next_actions', [])
        if not isinstance(targets, list) or not all(isinstance(target, str) for target in targets):
            raise ValueError('活动 MC 目标规则格式异常')
        transitions[source] = targets
    return {'available': True, 'robot_name': name, 'transitions': transitions,
            'source': 'active_mc_action_ruler', 'writes_sent': 0}


def inspect():
    try:
        return inspect_profile()
    except Exception as error:
        return {'available': False, 'reason': str(error), 'writes_sent': 0}


if __name__ == '__main__':
    print(json.dumps(inspect(), ensure_ascii=False))
