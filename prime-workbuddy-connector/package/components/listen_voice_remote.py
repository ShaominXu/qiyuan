"""Read the ASR stream using the robot's installed ROS interfaces."""

import json
import select
import sys

import rclpy
from aimdk_msgs.msg import AsrResult
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy


def main():
    topic = '/aima/agent/asr_result'
    report_ready = '--ready' in sys.argv[1:]
    collect_all = '--all' in sys.argv[1:]

    activate = '--activate' in sys.argv[1:]
    listening = not activate

    def emit(message):
        if listening and (collect_all or (message.is_final and message.text.strip())):
            print(json.dumps({
                'text': message.text,
                'event_id': message.event_id,
                'is_final': message.is_final,
                'language': message.language,
            }, ensure_ascii=True), flush=True)

    rclpy.init()
    node = rclpy.create_node('prime_cli_listen_voice')
    try:
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT,
                         durability=DurabilityPolicy.VOLATILE)
        node.create_subscription(AsrResult, topic, emit, qos)
        if activate:
            from aimdk_msgs.srv import StartVoiceInteraction
            client = node.create_client(StartVoiceInteraction, '/aimdk_5Fmsgs/srv/StartVoiceInteraction')
        if not report_ready:
            print(f'Listening on {topic}', file=sys.stderr, flush=True)
        while rclpy.ok():
            if select.select([sys.stdin], [], [], 0)[0]:
                if not activate or listening or sys.stdin.readline().strip() != 'start':
                    break
                request = StartVoiceInteraction.Request()
                request.source_app = 'prime-cli'
                request.start_wakeup = True
                future = client.call_async(request)
                rclpy.spin_until_future_complete(node, future, timeout_sec=8)
                response = future.result()
                if response is None:
                    raise RuntimeError('StartVoiceInteraction timed out')
                header = response.header
                if header.header.code or header.status.value not in (0, 1):
                    raise RuntimeError(f'StartVoiceInteraction failed: {header.message}')
                print('{"event":"activated"}', flush=True)
                listening = True
            if report_ready and node.count_publishers(topic) and (not activate or client.service_is_ready()):
                report_ready = False
                print('{"event":"ready"}', flush=True)
            rclpy.spin_once(node, timeout_sec=0.5)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
