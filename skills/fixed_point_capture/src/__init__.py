"""定点拍摄 skill 的内部模块。

    plan.py    排程 / 电量预算 / 形态判定（纯 Python）
    voice.py   语音指令解析：拍几张、隔多久、拍多久（纯 Python）
    store.py   会话目录、帧命名、清单、配额（纯 Python）
    frames.py  JPEG 朝向纠偏（EXIF 无损 / Pillow 物理旋转）
    sim.py     仿真取帧源（--sim，无 ROS2 也能跑）
    robot.py   ROS2 适配层（只在真机/仿真环境 import rclpy）

只有 robot.py 依赖 ROS2，其余模块可以在任何机器上跑，见 tools/selftest.py。
"""

__all__ = ["plan", "voice", "store", "frames", "sim", "robot"]
