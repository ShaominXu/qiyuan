---
name: q1-device-status
description: 查询 Q1 设备、网络和原厂动作库
---

使用 WorkBuddy 的本地终端。安装与认证见 `prime-cli` 技能。以下工具名均作为 `prime-cli <完整工具名>` 子命令执行，省略前缀的名称补上 `qiyuan_q1_`。已知工具和参数时立即通过 `--args` 或 `--args-file` 调用；仅参数未知或校验报错时查一次 `prime-cli describe <完整工具名>`。复用已知配置与授权，不展开规划、思考过程或反复确认，不额外执行 list/check/session status，也不重复读取已掌握的文档。

当前固件策略：不按版本号限制工具调用。旧文档中的特定固件只代表历史实测环境，不是允许列表。以真实接口回执、型号/SN 和运动状态判断；接口缺失或拒绝时准确报告，不宣称升级必然解决，不自动换接口重试动作。


直接调用用户请求的查询：设备信息用 qiyuan_get_robot_state，动作状态用 qiyuan_motion_task_status，动作库用 qiyuan_q1_list_native_actions。不先额外调用其他身份或能力查询；CLI 自行校验身份。检查不能执行动作。
