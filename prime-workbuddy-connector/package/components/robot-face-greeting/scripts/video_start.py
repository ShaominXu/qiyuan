"""Reuse the suite's single video reader without resuming a manual pause."""
import math
import time
from core import CAMERA_PORT
import video_control


def fresh(value):
    age = value.get('frame_age_seconds')
    return (value.get('state') == 'streaming' and value.get('online') is True
            and isinstance(age, (int, float)) and math.isfinite(age) and 0 <= age <= 1.5)


def ensure_video(port=CAMERA_PORT, timeout=25):
    if port != CAMERA_PORT or not 0 < timeout <= 60:
        raise ValueError('视频参数必须与本机配置一致')
    value = video_control.start(resume=False)
    started = value.get('started', False)
    deadline = time.monotonic() + timeout
    while True:
        if value.get('state') == 'stopped':
            raise ValueError('视频已手动暂停，请先明确开启视频')
        if value.get('state') == 'error':
            raise ValueError('视频连接失败：' + str(value.get('error', '')))
        if fresh(value):
            return {'ready': True, 'started': started, 'reused': not started,
                    'preview_url': value['local_url'], 'camera': value['camera'],
                    'frame_age_seconds': value['frame_age_seconds']}
        if time.monotonic() >= deadline:
            raise ValueError('尚无新鲜视频画面，未开启问候进程')
        time.sleep(.2)
        value = video_control.status()
