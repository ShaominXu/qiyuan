---
name: q1-camera
description: Q1 原生相机与本地预览
---

使用 WorkBuddy 的本地终端。安装与认证见 `prime-cli` 技能。以下工具名均作为 `prime-cli <完整工具名>` 子命令执行，省略前缀的名称补上 `qiyuan_q1_`。已知工具和参数时立即通过 `--args` 或 `--args-file` 调用；仅参数未知或校验报错时查一次 `prime-cli describe <完整工具名>`。复用已知配置与授权，不展开规划、思考过程或反复确认，不额外执行 list/check/session status，也不重复读取已掌握的文档。

当前固件策略：不按版本号限制工具调用。旧文档中的特定固件只代表历史实测环境，不是允许列表。以真实接口回执、型号/SN 和运动状态判断；接口缺失或拒绝时准确报告，不宣称升级必然解决，不自动换接口重试动作。


qiyuan_video_start 启动中心单目共享视频；qiyuan_get_camera_frame 取新鲜帧；qiyuan_camera_snapshot 仅用户要求时保存。不要从图片推断动作许可。qiyuan_video_stop 只释放当前 CLI 的视频订阅，其他预览、取帧、问候和虚拟摄像头继续使用；页面暂停或关闭只影响本窗口。旧 qiyuan_q1_ 别名仍兼容，使用 prime-cli list 中的完整名称。
