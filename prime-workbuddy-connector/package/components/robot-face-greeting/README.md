# 本地自动问候

安装器准备 Python 依赖后，WorkBuddy 可直接启动、检查、停止问候及预览欢迎词。

- 只做人脸检测和粗略年龄分组，不识别身份或性别。分组为 `child`、`young`、`adult`、`older`、`unknown` 和 `multiple`；低置信度使用通用问候。
- 检测每秒一次，连续三次稳定出现后触发；持续出现的人脸只问候一次。离开八秒后重置，整体冷却三十秒。
- 欢迎词在 `assets/greetings.json`，每组由开场、欢迎、结束片段随机组合，轮换记录仅存本机 `state_dir/greeting`。
- 相机画面只在内存中处理，不上传、不自动保存照片；明确调用视频快照工具时才保存一张 JPG。
- 发送一次 `PlayTts`。回执未知时暂停后续语音，不自动重发；停止问候不会撤回机器人已经接受的语音，也不会停止共享视频。
- 启动复用同一个视频读取服务；共享视频已手动暂停时，问候不会擅自恢复。
- 机器人断网时等待新画面，视频恢复后继续检测；未安装任何机器人开机脚本，不改变机器人原生摄像头或音频服务。

CLI：`python components/robot-face-greeting/scripts/control.py start|check|status|stop|preview`。
`start --dry-run --duration 30` 仅检测不播报；`preview --age-group unknown` 仅查看话术组合。
`check` 需要已经运行且有新鲜帧的视频服务，不会启动后台问候或发语音。

模型来源与声明见 `assets/models/NOTICE.txt` 和 `sources.json`。年龄结果来自旧模型、可能误判，不代表准确年龄；照片或屏幕中的人脸也可能被触发。
