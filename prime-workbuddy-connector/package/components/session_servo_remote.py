"""T1 SetServo operation using the Agent's shared ROS context/client."""

def align(spec, runtime):
    from aimdk_msgs.srv import SetServo
    from rosidl_runtime_py.convert import message_to_ordereddict
    from native_transform_remote import read_rpc
    target = spec.get('target')
    prepare = spec.get('prepare_transform', False)
    modes = {'biped': ('BIPED_STAND_DEFAULT', 'BIPED_LOCOMOTION_WBC'), 'quadruped': ('QUADRUPED_STAND_DEFAULT', 'QUADRUPED_LOCOMOTION_DEFAULT')}
    if target not in modes or type(prepare) is not bool or prepare and target != 'quadruped':
        raise ValueError('Invalid servo target')
    allowed = ('BIPED_LOCOMOTION_WBC',) if prepare else modes[target]
    if spec.get('source_action') not in allowed:
        raise ValueError('Body mode does not permit servo')
    # The authenticated Session owner verifies identity on connection and
    # reconnect. Keep the fresh body-mode read at the actual submission point.
    before = read_rpc('GetMcAction')['info']
    if before.get('action_desc') != spec['source_action'] or before.get('status', {}).get('value') != 100:
        raise RuntimeError('Robot body state changed; no servo sent')
    client = runtime.client(SetServo, '/aimdk_5Fmsgs/srv/SetServo')
    if not client.wait_for_service(timeout_sec=4):
        raise RuntimeError('SetServo unavailable')
    request = SetServo.Request()
    request.position = 90 if target == 'biped' else 0
    request.speed = 200
    future = client.call_async(request)
    runtime.wait(future, 8)
    if not future.done():
        return {'ok': False, 'submitted': True, 'error': 'SetServo result unknown; do not replay', 'automatic_retry': False}
    return {'ok': True, 'data': message_to_ordereddict(future.result()), 'transport': 'ssh_ros2_session',
            'requests_sent': 1, 'physical_position_confirmed': False}
