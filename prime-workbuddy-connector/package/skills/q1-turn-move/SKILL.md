---
name: q1-turn-move
description: Q1 原生转圈、转向与短距离移动
---

使用 WorkBuddy 的本地终端。安装与认证见 `prime-cli` 技能。以下工具名均作为 `prime-cli <完整工具名>` 子命令执行，省略前缀的名称补上 `qiyuan_q1_`。已知工具和参数时立即通过 `--args` 或 `--args-file` 调用；仅参数未知或校验报错时查一次 `prime-cli describe <完整工具名>`。复用已知配置与授权，不展开规划、思考过程或反复确认，不额外执行 list/check/session status，也不重复读取已掌握的文档。

当前固件策略：不按版本号限制工具调用。旧文档中的特定固件只代表历史实测环境，不是允许列表。以真实接口回执、型号/SN 和运动状态判断；接口缺失或拒绝时准确报告，不宣称升级必然解决，不自动换接口重试动作。


用户发起请求时直接调用 qiyuan_q1_turn 或 qiyuan_q1_move_distance。转向 left/right 约30度，half_turn/full_turn 是原厂约半圈/一圈，非精确角度定位。短移0.05～0.2米。scene_clear 仅兼容旧参数，不再要求人工确认或清理上一动作记录；无需调用 qiyuan_q1_confirm_motion_finished。提交保留原厂仲裁，不自动重发。停止用 qiyuan_q1_stop_motion，不能替代硬件急停。
