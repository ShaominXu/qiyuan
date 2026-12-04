"""Read-only inspection of the active T1's original speech and held-arm trajectories."""
import csv
import json
import math
from pathlib import Path
import re

JOINTS = [
    'FL_HIP_ROLL_Joint', 'FL_HIP_PITCH_Joint', 'FL_KNEE_Joint',
    'FR_HIP_ROLL_Joint', 'FR_HIP_PITCH_Joint', 'FR_KNEE_Joint',
]
HEADER = ['timeCNT'] + ['command_pos::' + name for name in JOINTS]
PROFILES = {
    2024: ('animation', 'T1_bi_talk_weak.csv'),
    2045: ('hold', 'Single_hand_left_lift.csv'),
    2046: ('hold', 'Single_hand_right_lift.csv'),
}


def inspect_resource(mc_root=Path('/robot/software/mc/bin'), motion_id=2024):
    import yaml
    if type(motion_id) is not int or motion_id not in PROFILES:
        raise ValueError('未开放此原厂上肢资源')
    animation_type, filename = PROFILES[motion_id]
    mc_root = mc_root.resolve()
    runtime = yaml.safe_load((mc_root / 'cfg/mc_T1.yaml.dump').read_text())['MotionControlModule']
    name = runtime['robot_name']
    if not isinstance(name, str) or not re.fullmatch(r'qd1_t\d+d\d+', name):
        raise ValueError('活动 MC 机型不是可识别的 T1')
    if Path(runtime['env_path']).resolve() != mc_root or runtime['config_path'] != './cfg/robot':
        raise ValueError('活动 MC 资源目录不匹配')
    model_root = mc_root / 'cfg/robot' / name
    settings = yaml.safe_load((model_root / 'action_setting.yaml').read_text())
    groups = settings['transition_actions']['BIPED_LOCOMOTION_WBC']
    if not any(runner.get('name') == 'animation_player' and
               runner.get('cfg_path') == './classic/animation_player.yaml'
               for group in groups for runner in group.get('runners', [])):
        raise ValueError('活动双足 WBC 模式未配置原厂动画播放器')
    player = yaml.safe_load((model_root / 'classic/animation_player.yaml').read_text())['planner']
    if {joint['name'] for joint in player['joints']} != set(JOINTS):
        raise ValueError('动画播放器的关节配置不匹配')
    library = yaml.safe_load((model_root / 'motion_list.yaml').read_text())
    matches = [entry for entry in library['motion_configs'] if str(entry.get('name')) == str(motion_id)]
    if len(matches) != 1 or matches[0].get('type') != 'ANIMATION':
        raise ValueError('当前机型未提供唯一的原厂上肢动画 ' + str(motion_id))
    custom = matches[0]['custom']
    if custom.get('animation_type') != animation_type or custom.get('trajectory_path') != './res/biped_upper_motion/' + filename:
        raise ValueError('动画不是已核对的原厂上肢轨迹')
    fps = custom.get('fps')
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(fps) or not 1 <= fps <= 240:
        raise ValueError('上肢动画采样率异常')
    resource = model_root / custom['trajectory_path']
    if not resource.resolve().is_relative_to(model_root.resolve()) or resource.stat().st_size > 2_000_000:
        raise ValueError('原厂上肢资源路径或大小异常')
    frames, previous_time = 0, 0
    with resource.open(newline='', encoding='utf-8-sig') as stream:
        reader = csv.reader(stream)
        if next(reader) != HEADER:
            raise ValueError('资源不是已核对的六关节上肢轨迹')
        for row in reader:
            if len(row) != len(HEADER):
                raise ValueError('上肢轨迹列数异常')
            values = [float(value) for value in row]
            if not all(math.isfinite(value) for value in values) or values[0] <= previous_time:
                raise ValueError('上肢轨迹数据或时间顺序异常')
            previous_time = values[0]
            frames += 1
    if not 1 <= frames <= fps * 30:
        raise ValueError('上肢轨迹时长异常')
    return {'available': True, 'motion_id': motion_id, 'animation_type': animation_type, 'robot_name': name,
            'ani_path': str(resource), 'frames': frames, 'fps': fps,
            'duration_seconds': frames / fps, 'source': 'active_mc_original_upper_body_resource',
            'writes_sent': 0}


def inspect(motion_id=2024):
    try:
        return inspect_resource(motion_id=motion_id)
    except Exception as error:
        return {'available': False, 'reason': '未核对到 T1 原厂上肢资源：' + str(error), 'writes_sent': 0}


if __name__ == '__main__':
    import sys
    request = json.loads(sys.stdin.readline() or '{}')
    print(json.dumps(inspect(request.get('motion_id', 2024)), ensure_ascii=False))
