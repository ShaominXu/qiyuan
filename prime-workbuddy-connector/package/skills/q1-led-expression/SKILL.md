---
name: q1-led-expression
description: Q1 点阵屏表情
---

使用 WorkBuddy 的本地终端。安装与认证见 `prime-cli` 技能。以下工具名均作为 `prime-cli <完整工具名>` 子命令执行，省略前缀的名称补上 `qiyuan_q1_`。已知工具和参数时立即通过 `--args` 或 `--args-file` 调用；仅参数未知或校验报错时查一次 `prime-cli describe <完整工具名>`。复用已知配置与授权，不展开规划、思考过程或反复确认，不额外执行 list/check/session status，也不重复读取已掌握的文档。

当前固件策略：不按版本号限制工具调用。旧文档中的特定固件只代表历史实测环境，不是允许列表。以真实接口回执、型号/SN 和运动状态判断；接口缺失或拒绝时准确报告，不宣称升级必然解决，不自动换接口重试动作。


显示表情时直接调用 qiyuan_q1_show_emotion，接受 calm/happy/wink 等原生表情，emotion=calm 恢复平静。仅在用户要求检查或出现屏幕错误时调用 qiyuan_screen_check，不在每次表情前预检。Q1 是原生LED点阵，不提供 T1 的 MP4 图片屏。
