"""Versioned CLI-owned Agent deployment and reconnectable SSH relay."""
import base64
import hashlib
import json
from pathlib import Path
import shlex

BOOTSTRAP = r'''
import base64,fcntl,hashlib,json,os,select,socket,subprocess,sys,time
from pathlib import Path
spec=json.loads(sys.stdin.buffer.readline(2*1024*1024))
root=Path.home()/'.prime-cli'/'agents'/spec['name']
root.mkdir(parents=True,exist_ok=True,mode=0o700)
if root.is_symlink():raise RuntimeError('Agent directory is a symlink')
sock=root/'agent.sock'
with (root/'start.lock').open('a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX)
 probe=socket.socket(socket.AF_UNIX)
 try:
  probe.settimeout(1);probe.connect(str(sock));healthy=True
 except (FileNotFoundError,ConnectionRefusedError):healthy=False
 finally:probe.close()
 if not healthy:
  sock.unlink(missing_ok=True)
  for name,encoded in spec['sources'].items():
   if '/' in name or not name.endswith('.py'):raise ValueError('Invalid source')
   target=root/name
   if target.is_symlink():raise RuntimeError('Agent source is a symlink')
   temporary=root/(name+'.tmp');temporary.write_bytes(base64.b64decode(encoded,validate=True));os.chmod(temporary,0o600);temporary.replace(target)
  with (root/'agent.log').open('ab') as log:
   child=subprocess.Popen([sys.executable,'-B','-u',str(root/'session_agent.py'),spec['model'],spec['serial']],cwd=root,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
  deadline=time.monotonic()+12
  while not sock.exists():
   if child.poll() is not None or time.monotonic()>deadline:raise RuntimeError('Agent startup failed')
   time.sleep(.05)
connection=socket.socket(socket.AF_UNIX);connection.connect(str(sock))
while True:
 ready,_,_=select.select([connection,sys.stdin.buffer],[],[])
 if connection in ready:
  data=connection.recv(65536)
  if not data:break
  sys.stdout.buffer.write(data);sys.stdout.buffer.flush()
 if sys.stdin.buffer in ready:
  data=os.read(sys.stdin.fileno(),65536)
  if not data:break
  connection.sendall(data)
connection.close()
'''


def bundle():
    from suite_common import MODEL, SERIAL, SETTINGS_PATH
    root = Path(__file__).resolve().parent
    sources = {name: base64.b64encode((root / name).read_bytes()).decode() for name in (
        'session_agent.py', 'session_servo_remote.py', 'native_transform_remote.py', 'q1_esr_manager.py', 'q1_esr_service.py',
        't1_speech_resource_remote.py', 't1_motion_profile_remote.py')}
    sources['q1_esr_stream_probe.py'] = base64.b64encode((root.parent / 'examples/q1_esr_stream_probe.py').read_bytes()).decode()
    version = hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()[:16]
    owner = hashlib.sha256((str(Path.home()) + str(SETTINGS_PATH)).encode()).hexdigest()[:16]
    return {'name': owner + '-' + version, 'sources': sources, 'model': MODEL, 'serial': SERIAL}


def bootstrap_command():
    command = 'source /opt/ros/humble/setup.bash >/dev/null && source /robot/software/interface/setup.bash >/dev/null && exec /usr/bin/python3 -B -u -c ' + shlex.quote(BOOTSTRAP)
    return 'bash -c ' + shlex.quote(command)
