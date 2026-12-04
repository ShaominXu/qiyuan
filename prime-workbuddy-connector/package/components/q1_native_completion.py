"""Read-only completion tracking for one native Q1 interaction."""
import re
import time

LOG = '/robot/persist/log/task_engine/task_engine.log'


def motion_task(text, source, motion_id):
    requests = [line for line in text.splitlines()
                if 'Received InteractWithId request' in line and 'type: 4,' in line]
    if len(requests) > 1:
        raise RuntimeError('另一动作请求介入，完成状态未知；不继续播报、不重发')
    own = [line for line in requests if 'source: ' + source in line
           and '(' + str(motion_id) + ')' in line]
    if not own:
        return None
    following = text[text.index(own[0]):]
    traces = re.findall(r'\[trace:([^\]]+)\] dispatch task=InteractionTask', following)
    if len(set(traces)) > 1:
        raise RuntimeError('原厂任务归属不明确，不继续播报')
    if not traces:
        return None
    scoped = '\n'.join(line for line in following.splitlines() if '[trace:' + traces[0] + ']' in line)
    match = re.search(r'MotionSkill::.*motion_id: ' + str(motion_id) + r',.*task_id: (\d+)', scoped)
    if not match:
        return None
    return {'trace_id': traces[0], 'native_task_id': int(match[1]),
            'dispatch_completed': 'task=InteractionTask completed' in scoped}


class CompletionWatch:
    def __init__(self, ssh):
        self.sftp = ssh.open_sftp()
        stat = self.sftp.stat(LOG)
        self.offset = stat.st_size
        self.modified = stat.st_mtime

    def close(self):
        self.sftp.close()

    def read(self):
        stat = self.sftp.stat(LOG)
        if stat.st_size < self.offset or stat.st_size - self.offset > 2000000 or stat.st_mtime < self.modified:
            raise RuntimeError('原厂日志被轮转或截断，动作完成未知，不继续播报')
        with self.sftp.open(LOG, 'rb') as stream:
            stream.seek(self.offset)
            return stream.read(2000001).decode('utf-8', errors='replace')

    def wait(self, source, motion_id, rpc, timeout=90, pause=time.sleep, now=time.monotonic):
        started = now()
        while now() - started < timeout:
            task = motion_task(self.read(), source, motion_id)
            if task and task['dispatch_completed']:
                response = rpc('GetMcPresetMotionState', {
                    'request': {'header': {}, 'task_id': task['native_task_id']}}).get('response', {})
                state = response.get('state', {})
                if response.get('header', {}).get('code') != 0 or state.get('reason', 0) != 0:
                    raise RuntimeError('原厂动画状态查询失败，不继续播报')
                # InteractionTask completes after dispatching its motion and NLG.
                # Wait for the actual preset player to finish, never that log alone.
                if state.get('value') == 1:
                    return dict(task, completed=True, elapsed_seconds=round(now()-started, 3),
                                evidence='native_dispatch_and_preset_player_idle',
                                physical_completion_confirmed=False)
                if state.get('value') != 400:
                    raise RuntimeError('原厂动画状态异常，完成未知，不继续播报')
            pause(.25)
        raise RuntimeError('等待原厂动作完成超时，不继续播报、不重发')
