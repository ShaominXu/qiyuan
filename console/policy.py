"""Pure command validation and documented T1 transition paths."""
import math

NAMES = {1: 'PASSIVE_DEFAULT', 101: 'QUADRUPED_STAND_DEFAULT',
         102: 'QUADRUPED_LOCOMOTION_DEFAULT', 10: 'QUADRUPED_TO_BIPED',
         20: 'BIPED_TO_QUADRUPED', 300: 'BIPED_LOCOMOTION_WBC'}

def validate(command):
    name = command.get('action')
    if name not in ('quadruped', 'biped', 'turn', 'move'):
        raise ValueError('不支持的动作')
    result = {'action': name}
    if name == 'move':
        direction = command.get('direction')
        if direction not in ('forward', 'backward'):
            raise ValueError('请选择前进或后退')
        result['direction'] = direction
    if name == 'turn':
        if 'degrees' in command:
            raise ValueError('固定角度转向已移除，请使用按住转向')
        direction = command.get('direction', 'left')
        if direction not in ('left', 'right'):
            raise ValueError('无效转向')
        result['direction'] = direction
    return result

def path(action, current):
    routes = {
        'quadruped': {1: [(101, 101)], 101: [], 102: [(101, 101)],
                      300: [(20, 102), (101, 101)]},
        'biped': {101: [(102, 102), (10, 300)], 102: [(10, 300)], 300: []},
    }
    if action not in routes or current not in routes[action]:
        raise ValueError('当前姿态不支持此转换，请先检查机器人状态')
    return routes[action][current]
