---
name: q1-media
description: Q1 电脑音频、欢迎词和可选虚拟摄像头
---

使用 WorkBuddy 的本地终端。安装与认证见 `prime-cli` 技能。以下工具名均作为 `prime-cli <完整工具名>` 子命令执行，省略前缀的名称补上 `qiyuan_q1_`。已知工具和参数时立即通过 `--args` 或 `--args-file` 调用；仅参数未知或校验报错时查一次 `prime-cli describe <完整工具名>`。复用已知配置与授权，不展开规划、思考过程或反复确认，不额外执行 list/check/session status，也不重复读取已掌握的文档。

当前固件策略：不按版本号限制工具调用。旧文档中的特定固件只代表历史实测环境，不是允许列表。以真实接口回执、型号/SN 和运动状态判断；接口缺失或拒绝时准确报告，不宣称升级必然解决，不自动换接口重试动作。


使用 prime-cli list 中的完整工具名，旧 qiyuan_q1_ 别名仍兼容。用户要求播放时直接调用 play_audio，要求建立音频桥时调用 setup_audio_bridge；stop_audio 停止。按用户要求直接 start_auto_greeting / stop_auto_greeting，不识别人脸身份。仅在用户要求检查或出现实际链路错误时使用 audio_check / check_auto_greeting，不把检查设为每次操作的前置步骤。虚拟摄像头要求OBS设备，缺失必须报告，不冒充可用。
