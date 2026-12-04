"""Read-only inspection of the active Q1's original speech trajectory."""
import csv
import json
import math
import re
from pathlib import Path

JOINTS = [
    'left_shoulder_pitch_joint', 'left_shoulder_roll_joint',
    'left_shoulder_yaw_joint', 'left_elbow_joint',
    'right_shoulder_pitch_joint', 'right_shoulder_roll_joint',
    'right_shoulder_yaw_joint', 'right_elbow_joint',
    'waist_roll_joint', 'waist_yaw_joint',
]


def inspect_resource(mc_root=Path('/robot/software/mc/bin'), variant='A'):
    motions = {'A': 3012, 'B': 3013, 'C': 3014}
    if variant not in motions:
        raise ValueError('仅支持原厂讲话动作 A/B/C')
    import yaml
    mc_root = mc_root.resolve()
    runtime = yaml.safe_load((mc_root / 'cfg/mc_Q1.yaml.dump').read_text())
    config = runtime['MotionControlModule']
    name = config['robot_name']
    if not isinstance(name, str) or not re.fullmatch(r'q1_t\d+d\d+', name):
        raise ValueError('活动 MC 机型不是可识别的 Q1')
    if Path(config['env_path']).resolve() != mc_root or config['config_path'] != './cfg/robot':
        raise ValueError('活动 MC 资源目录不匹配')
    model_root = mc_root / 'cfg/robot' / name
    settings = yaml.safe_load((model_root / 'action_setting.yaml').read_text())
    groups = settings['transition_actions']['BIPED_WHOLE_BODY_CTRL']
    if not any(runner.get('name') == 'q1_animation_player' and
               runner.get('cfg_path') == './classic/animation_player.yaml'
               for group in groups for runner in group.get('runners', [])):
        raise ValueError('活动全身控制模式未配置原厂动画播放器')
    player = yaml.safe_load((model_root / 'classic/animation_player.yaml').read_text())
    if player.get('default_fps') != 120 or player.get('planner', {}).get('enable') is not True:
        raise ValueError('动画采样率或原厂过渡规划配置不匹配')
    if set(player['planner']['upper_joints_name']) != set(JOINTS):
        raise ValueError('动画播放器的关节配置不匹配')
    motion_id = motions[variant]
    resource = model_root / f'res/upper_body_motion/q1_{motion_id}_讲话动作{variant}.csv'
    if not resource.resolve().is_relative_to(model_root.resolve()) or resource.stat().st_size > 2_000_000:
        raise ValueError('原厂讲话资源路径或大小异常')
    frames = 0
    with resource.open(newline='', encoding='utf-8-sig') as stream:
        reader = csv.reader(stream)
        if next(reader) != JOINTS:
            raise ValueError('讲话资源不是已核对的十关节上肢轨迹')
        for row in reader:
            if len(row) != len(JOINTS) or not all(math.isfinite(float(v)) for v in row):
                raise ValueError('讲话轨迹数据异常')
            frames += 1
    if not 1 <= frames <= 3600:
        raise ValueError('讲话轨迹时长异常')
    return {'available': True, 'motion_id': motion_id, 'variant': variant, 'robot_name': name,
            'ani_path': str(resource), 'frames': frames, 'fps': 120,
            'duration_seconds': frames / 120, 'source': 'active_mc_original_upper_body_resource',
            'writes_sent': 0}


if __name__ == '__main__':
    try:
        import sys
        spec = json.loads(sys.stdin.read(1024) or '{}')
        result = inspect_resource(variant=spec.get('variant', 'A'))
    except Exception as error:
        result = {'available': False, 'reason': '未核对到原厂讲话资源：' + str(error), 'writes_sent': 0}
    print(json.dumps(result, ensure_ascii=False))
