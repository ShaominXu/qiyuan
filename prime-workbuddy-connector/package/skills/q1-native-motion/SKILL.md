---
name: q1-native-motion
description: Q1 原厂人形动作、收纳、趴下与起身
---

使用 WorkBuddy 的本地终端。安装与认证见 `prime-cli` 技能。以下工具名均作为 `prime-cli <完整工具名>` 子命令执行，省略前缀的名称补上 `qiyuan_q1_`。已知工具和参数时立即通过 `--args` 或 `--args-file` 调用；仅参数未知或校验报错时查一次 `prime-cli describe <完整工具名>`。复用已知配置与授权，不展开规划、思考过程或反复确认，不额外执行 list/check/session status，也不重复读取已掌握的文档。

当前固件策略：不按版本号限制工具调用。旧文档中的特定固件只代表历史实测环境，不是允许列表。以真实接口回执、型号/SN 和运动状态判断；接口缺失或拒绝时准确报告，不宣称升级必然解决，不自动换接口重试动作。


用户发起动作请求时直接调用 qiyuan_q1_native_action。原厂收纳 fold_pose、趴下 lie_face_down、仰躺 lie_down、起身 stand_up；站立时才执行手势、舞蹈。不调用 T1 双足四足接口，不自动解除保护。scene_clear 仅兼容旧参数，不再要求人工确认上一动作或本次现场后才能提交。不可打断姿态动作遵守原厂保护条件。受理不等于完成，不自动重发。最近请求只供查询；不要求调用 qiyuan_q1_confirm_motion_finished，旧记录不阻止下一次请求。

需要做完预设动作再播报时，将 native_action 和关闭 gestures 的语音项放入同一 batch，CLI 自动按顺序执行。单项 native_action 可传 wait_for_completion=true 自动等待本次原厂动画播放器结束。完成检测仅为控制器证据，受理或任务派发完成不等于实体动作完成；超时或归属不明时不继续播报、不重发。
