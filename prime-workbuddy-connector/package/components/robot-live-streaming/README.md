# OBS Virtual Camera

入口：`python components/robot-live-streaming/virtual_camera.py start|status|stop`。

复用本地视频读取服务，把画面输出到 OBS Virtual Camera。输出尺寸为 640×480、输出节奏为 30 fps；摄像头原始帧率仍由机器人决定，不增加原始细节或真实采集帧率。断流超过三秒就显示重连占位画面，避免把旧画面当成实时画面。

需要本机安装官方 OBS。Windows 使用 OBS 自带的虚拟摄像头设备；macOS 13 及以上需要 OBS 30 或更高版本，先在 OBS 点击一次“启动虚拟摄像头”和“停止虚拟摄像头”，完成系统提示，再关闭 OBS 的虚拟摄像头输出。一个 OBS 虚拟摄像头只能由一个生产者输出；本工具不会停掉另一个应用的输出。组件缺失或被占用时返回 `needs_component` 和原因。

macOS 连接流程按 pyvirtualcam 官方要求实现，未做 Mac 真机验证。依赖项目：https://github.com/letmaik/pyvirtualcam 。本工具不自动安装驱动、不公开推流、也不占用麦克风。虚拟摄像头本身只有视频，直播软件的麦克风应另选电脑麦克风。

后台控制只监听随机本机回环端口，用实例 UUID 和会话 token 验证；状态文件在配置的 `state_dir`，不按旧 PID 强制结束任何进程。`stop` 保留共享视频和自动问候。
