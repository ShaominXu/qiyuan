"""Same-device video discovery shared by configuration profiles on this computer."""
import hashlib
import json
from pathlib import Path
from suite_common import HOST, SERIAL, MODEL, CAMERA, SETTINGS, STATE


def broker_directory():
    try:
        profile = json.loads((STATE / 'credentials/profile.json').read_text())
        pin = profile['host_key_sha256']
    except (OSError, ValueError, KeyError):
        pin = HOST  # Before authentication only; startup still verifies real identity.
    identifier = hashlib.sha256(json.dumps([pin, MODEL, SERIAL, CAMERA]).encode()).hexdigest()[:24]
    return Path.home() / '.prime-cli/video' / identifier


def camera_port():
    try:
        meta = json.loads((broker_directory() / 'video-session.json').read_text())
        return int(meta['port'])
    except (OSError, ValueError, KeyError):
        return int(SETTINGS.get('camera_local_port', 8765))
