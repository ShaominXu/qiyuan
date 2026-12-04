"""Local face detection, coarse age estimates, and restricted greeting RPC."""
import json
import math
import sys
import time
import urllib.request
import uuid
from collections import deque
from pathlib import Path
from welcome import AGE_GROUPS, WelcomePicker, greeting_text, load_greetings, welcome_variants

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from suite_common import HOST, SERIAL, SETTINGS, FIRMWARE, MODEL, VIDEO_APP_ID, CAMERA, rpc as shared_rpc
from video_broker_state import camera_port
CAMERA_PORT = camera_port()

APP_ID = 'workbuddy-local-face-greeting'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class CameraUnavailable(Exception):
    pass


class SpeechUnconfirmed(Exception):
    pass


def read_http(url, data=None, headers=None, timeout=5, limit=2 * 1024 * 1024):
    request = urllib.request.Request(url, data=data, headers=headers or {})
    with OPENER.open(request, timeout=timeout) as response:
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError('接口回执过大')
        return body, response.headers.get_content_type()


def camera_status():
    body, kind = read_http(f'http://127.0.0.1:{camera_port()}/api/status')
    if kind != 'application/json':
        raise CameraUnavailable('本地端口不是预期的视频服务')
    value = json.loads(body)
    if (value.get('app_id') != VIDEO_APP_ID or value.get('host') != HOST
            or value.get('serial') != SERIAL or value.get('camera') != CAMERA):
        raise CameraUnavailable('视频服务或机器人身份不匹配')
    age = value.get('frame_age_seconds')
    if (value.get('online') is not True or value.get('state') != 'streaming'
            or not isinstance(age, (int, float)) or not math.isfinite(age) or not 0 <= age <= 1.5):
        raise CameraUnavailable('视频未播放或画面已过期；请在本地预览中继续播放')
    return value


def camera_frame():
    before = camera_status()
    body, kind = read_http(f'http://127.0.0.1:{camera_port()}/frame.jpg')
    if kind != 'image/jpeg' or not body.startswith(b'\xff\xd8') or not body.endswith(b'\xff\xd9'):
        raise CameraUnavailable('没有收到有效 JPEG 画面')
    after = camera_status()
    if after['frames'] < before['frames']:
        raise CameraUnavailable('视频服务重启，请等待新画面')
    return body, after


def rpc(service, payload=None):
    if service not in {'GetRobotState', 'GetMute', 'GetVolume', 'PlayTts'}:
        raise ValueError('此技能不支持该机器人接口')
    return shared_rpc(service, payload)


def verify_robot(call=rpc):
    identity = call('GetRobotState')
    if identity.get('series') != MODEL or identity.get('sn') != SERIAL:
        raise ValueError('机器人身份不匹配，未发送问候')
    return identity


def audio_status(call=rpc):
    identity = verify_robot(call)
    volume = call('GetVolume').get('audio_volume')
    muted = call('GetMute').get('is_mute')
    if not isinstance(volume, (int, float)) or not math.isfinite(volume) or not isinstance(muted, bool):
        raise ValueError('无法核对机器人音频状态，未发送问候')
    return {'volume': volume, 'muted': muted, 'can_speak': volume > 0 and not muted,
            'firmware': identity.get('software_version')}


def send_greeting(group, stop_event, call=rpc, ready=camera_status, picker=None):
    """Never retry PlayTts; an uncertain result must latch the monitor silent."""
    load_greetings()
    audio = audio_status(call)
    if not audio['can_speak']:
        return {'outcome': 'muted', **audio, 'speech_requests_sent': 0}
    ready()  # A fresh frame is required immediately before speech.
    if stop_event.is_set():
        return {'outcome': 'stopped', 'speech_requests_sent': 0}
    text = greeting_text(group, picker)
    try:
        result = call('PlayTts', {'header': {}, 'tts_req': {
            'text': text, 'priority_level': {'value': 6}, 'priority_weight': 0,
            'domain': 'workbuddy-face-greeting', 'trace_id': str(uuid.uuid4()),
            'is_interrupted': False}})
        if result.get('tts_resp', {}).get('is_success') is not True:
            raise ValueError('未收到成功回执')
    except Exception as error:
        raise SpeechUnconfirmed(f'问候回执未确认，可能已进入队列；已暂停后续播报。{error}') from error
    return {'outcome': 'accepted', 'text': text, 'speech_requests_sent': 1,
            'playback_completion_confirmed': False}


def load_mean(path, np):
    """Read the original Caffe BlobProto mean without installing Caffe/protobuf."""
    raw = path.read_bytes()
    offset, fields, floats = 0, {}, None

    def varint():
        nonlocal offset
        value, shift = 0, 0
        while offset < len(raw) and shift < 70:
            byte = raw[offset]
            offset += 1
            value |= (byte & 127) << shift
            if not byte & 128:
                return value
            shift += 7
        raise ValueError('Caffe 均值文件无效')

    while offset < len(raw):
        tag = varint()
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            fields[field] = varint()
        elif wire == 2:
            length = varint()
            block = raw[offset:offset + length]
            if len(block) != length:
                raise ValueError('Caffe 均值文件不完整')
            offset += length
            if field == 5:
                floats = np.frombuffer(block, dtype='<f4')
        elif wire in (1, 5):
            offset += 8 if wire == 1 else 4
        else:
            raise ValueError('Caffe 均值文件字段无效')
    shape = (fields.get(2), fields.get(3), fields.get(4))
    if shape != (3, 256, 256) or floats is None or floats.size != 3 * 256 * 256:
        raise ValueError('年龄模型均值尺寸不匹配')
    return floats.reshape(shape)


def coarse_age(probabilities):
    # Model bins: 0-2, 4-6, 8-12, 15-20, 25-32, 38-43, 48-53, 60-100.
    if len(probabilities) != 8 or any(not math.isfinite(float(p)) or p < 0 for p in probabilities):
        return 'unknown'
    scores = [('child', sum(probabilities[:3])), ('young', sum(probabilities[3:5])),
              ('adult', sum(probabilities[5:7])), ('older', probabilities[7])]
    scores.sort(key=lambda item: item[1], reverse=True)
    return scores[0][0] if scores[0][1] >= 0.85 and scores[0][1] - scores[1][1] >= 0.25 else 'unknown'


class Vision:
    def __init__(self):
        import cv2
        import numpy as np
        self.cv, self.np = cv2, np
        cv2.setNumThreads(2)
        models = ROOT / 'assets' / 'models'
        # Read with Python, then use memory overloads: native Windows file I/O can
        # reject a Chinese username even when the model exists.
        self.detector = cv2.FaceDetectorYN.create('onnx', np.frombuffer((models / 'face.onnx').read_bytes(), dtype=np.uint8), np.empty(0, dtype=np.uint8), (640, 480), 0.9, 0.3, 5000)
        self.age = cv2.dnn.readNetFromCaffe(np.frombuffer((models / 'age.prototxt').read_bytes(), dtype=np.uint8), np.frombuffer((models / 'age.caffemodel').read_bytes(), dtype=np.uint8))
        self.mean = load_mean(models / 'age.mean', np)

    def estimate_age(self, image, box):
        cv, np = self.cv, self.np
        x, y, w, h = box
        if min(w, h) < 96:
            return 'unknown'
        height, width = image.shape[:2]
        x1, y1 = max(0, int(x - w * .15)), max(0, int(y - h * .15))
        x2, y2 = min(width, int(x + w * 1.15)), min(height, int(y + h * 1.15))
        crop = image[y1:y2, x1:x2]
        if crop.size == 0:
            return 'unknown'
        resized = cv.resize(crop, (256, 256)).astype(np.float32).transpose(2, 0, 1)
        # BGR, original full mean, original 227px center crop.
        blob = (resized - self.mean)[:, 14:241, 14:241].copy()[None, ...]
        self.age.setInput(blob)
        return coarse_age(self.age.forward().reshape(-1).tolist())

    def analyze(self, jpeg, age_enabled=True):
        cv, np = self.cv, self.np
        image = cv.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv.IMREAD_COLOR)
        if image is None or image.shape[0] > 2160 or image.shape[1] > 3840:
            raise CameraUnavailable('摄像头图像无效或尺寸过大')
        rotations = (0, 180)
        found, orientation = [], 0
        for rotation in rotations:
            candidate = image if rotation == 0 else cv.rotate(image, cv.ROTATE_180)
            self.detector.setInputSize((candidate.shape[1], candidate.shape[0]))
            _, faces = self.detector.detect(candidate)
            detections = []
            for face in [] if faces is None else faces:
                x, y, w, h = map(float, face[:4])
                if all(math.isfinite(v) for v in (x, y, w, h)) and min(w, h) >= 40:
                    detections.append({'box': (x, y, w, h), 'score': float(face[-1])})
            if detections:
                found, image, orientation = detections, candidate, rotation
                break
        found.sort(key=lambda face: face['box'][2] * face['box'][3], reverse=True)
        # Classify only a single person; groups receive one neutral group greeting.
        for face in found:
            face['group'] = self.estimate_age(image, face['box']) if age_enabled and len(found) == 1 else 'unknown'
        return found, orientation


def overlap(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    area = max(0, x2 - x1) * max(0, y2 - y1)
    return area / (a[2] * a[3] + b[2] * b[3] - area) if area else 0


class GreetingGate:
    """One greeting per continuous face episode; no biometric identification."""
    def __init__(self, cooldown=30, empty_seconds=8):
        self.cooldown, self.empty_seconds = cooldown, empty_seconds
        self.tracks = []
        self.last_face = None
        self.empty_since = None
        self.last_empty = None
        self.last_attempt = -math.inf
        self.greeted = False

    def interrupt(self):
        # Lost camera frames are not evidence that people have left.
        self.tracks = []
        self.empty_since = self.last_empty = None

    def update(self, faces, now):
        if not faces:
            self.tracks = []
            if self.last_empty is None or now - self.last_empty > 2.5:
                self.empty_since = now
            self.last_empty = now
            if now - self.empty_since >= self.empty_seconds:
                self.greeted = False
            return None
        self.last_face = now
        self.empty_since = self.last_empty = None
        updated, available = [], list(self.tracks)
        for face in faces:
            candidates = [(overlap(face['box'], track['box']), index) for index, track in enumerate(available)
                          if now - track['last'] <= 2.5]
            score, index = max(candidates, default=(0, -1))
            if score >= .25:
                track = available.pop(index)
                track['hits'] += 1
            else:
                track = {'hits': 1, 'first': now, 'groups': deque(maxlen=3)}
            track.update(box=face['box'], last=now)
            track['groups'].append(face.get('group', 'unknown'))
            updated.append(track)
        self.tracks = updated
        stable = [track for track in updated if track['hits'] >= 3 and now - track['first'] >= 2]
        if not stable or self.greeted or now - self.last_attempt < self.cooldown:
            return None
        if len(faces) > 1:
            return 'multiple'
        groups = list(stable[0]['groups'])
        return groups[0] if len(groups) == 3 and len(set(groups)) == 1 else 'unknown'

    def claim(self, now):
        # Claim before I/O so timeout or camera jitter cannot trigger retries.
        self.greeted = True
        self.last_attempt = now
