# 弱依赖：教 agent 使用 Prime CLI

[skill 开发总览](README.md) · [强依赖指南](strong-dependency.md) · [完整工具清单](../../工具清单.md)

执行链：**用户 → WorkBuddy / agent → skill 说明 → 本机 prime-cli → 机器人**。skill 不需要 Prime CLI 源码，只需要宿主电脑安装 CLI、完成设备配置，并能够执行本机命令。没有本机执行环境的宿主只能提供命令。

## 1. 当前 CLI 开放的机器人功能

2.1.17 注册 Q1 36 项、T1 49 项工具。完整名称与关键参数见[工具清单](../../工具清单.md)；注册表示 CLI 已开放该入口，实机可用性仍取决于接口、资源与当前状态。

| 能力 | Q1 | T1 | 可构建的 skill |
| --- | --- | --- | --- |
| 身份 / 网络 | 型号、SN、固件、网络 | 另有运动状态、速度来源、Wi-Fi、运行模式、音量查询 | 设备状态报告 |
| 讲话 / 问答 | 文字与文件朗读、ESR 问答、快速反馈 | 文字与文件朗读、原生语音交互、快速反馈 | 介绍、问答、语言练习 |
| 原厂动作 | 挥手、握手、舞蹈、姿态等开放动作 | 左右挥手、握手、比心、喜悦挥动、讲话动作 | 欢迎、演示 |
| 移动与姿态 | 转向 / 转圈、0.05～0.2 米短移 | 双足 / 四足变形、基本姿态、限时速度流、四足短移、舞蹈、头部校正 | 经授权的动作任务 |
| 表情 / 屏幕 | 点阵表情、点阵屏检查、设置音量 | 展示图片、恢复原厂表情、屏幕检查 | 表情反馈、图片展示 |
| 相机 / 视频 | 新鲜帧、截图、本地预览、共享视频 | 同左，支持形态对应的画面方向 | 看图、巡检、预览 |
| 音频 / 问候 / 虚拟摄像头 | 文件播放、内存桥、自动年龄问候、OBS 虚拟摄像头 | 同左 | 欢迎台、媒体任务 |
| 组合执行 | 参数校验、资源冲突检测、batch 回执 | 同左 | 挥手后介绍 |

辅助子命令不计入工具数量：`setup`、`auth`、`check`、`set`、`session`、`install-skill`、`listen-voice` 和 Q1 的 `cleanup-voice`。`listen-voice` 将每条非空最终识别结果输出为一行 JSON，订阅 `/aima/agent/asr_result`；它与 Q1 `ask_question` 的 `/prime/asr/result` ESR 问答链路不同。

能力或参数未知时查询：

```sh
prime-cli list --model q1
prime-cli list --model t1
prime-cli describe qiyuan_ask_question --model q1
prime-cli describe qiyuan_transform --model t1
```

这些查询无需连接设备。已知工具和参数时直接调用，不必为每次请求重复 `list`、`describe` 或预检。通用功能使用 `qiyuan_*`，Q1 特有功能保留 `qiyuan_q1_*`；旧 Q1 别名仍兼容，不能用于假定 T1 支持同名功能。

## 2. 最小 skill 目录与模板

```text
robot-introduction/
├── SKILL.md
└── references/
    └── receipts.md
```

下面可以作为 `SKILL.md` 起点；接入自己宿主时按其技能格式和导入规则调整。设备安装与认证复用现成 [Prime CLI 主技能](../../../skills/prime-cli/SKILL.md)，业务技能只定义自己的任务。

````markdown
---
name: robot-introduction
description: 用户要求启元 Q1 或 T1 挥手并介绍自己时，通过本机 Prime CLI 执行。
---

# 机器人介绍

1. 使用当前对话已确认的型号与 Prime CLI 配置路径；缺少目标时一次问清。
2. 从用户提供的内容生成介绍正文。动态正文以 JSON 序列化写入请求文件，使用 --args-file；不拼接进 shell。
3. 使用 qiyuan_batch 组合原厂挥手与 qiyuan_speak_text。讲话项 gestures=false；Q1 动作为 qiyuan_q1_native_action，T1 为 qiyuan_native_action。
4. T1 挥手的 scene_clear=true 仅在用户已确认本次动作范围无人且无遮挡时传入；Q1 动作与 T1 transform 不要求这一人工确认。
5. batch 会先等待挥手任务完成，再提交介绍；等待失败时读取 skipped 回执，不单独补发介绍。
6. 不逐条启停 Session。超时或结果未知时保留 request_id，不重发，按原配置查询 request-status。
7. 读取退出码、外层 ok 和各项 result；按实际回执说明动作完成证据与语音受理情况。

详细回执约定见 [回执说明](references/receipts.md)。
````

`references/receipts.md` 可保存本指南第 4 节的回执规则。发布技能时保留完整目录与相对路径，导入 ZIP 而非仅上传 `SKILL.md`；CLI 与 skill 分别安装更新。

## 3. 调用示例

下列示例为 macOS / POSIX shell。Windows 或动态参数使用 UTF-8 JSON 文件，见[用户安装文档](../../user/installation.md)。设备有多个配置时，每次加 `--settings PATH`。

单项介绍、问答与 Q1 表情：

```sh
prime-cli qiyuan_speak_text --model q1 --args '{"text":"我是启元机器人，很高兴见到你。","gestures":false}'
prime-cli qiyuan_ask_question --model q1 --args '{"question":"你想参观哪个展区？","quick_reply":"收到","timeout_seconds":20,"gestures":false}'
prime-cli qiyuan_q1_show_emotion --model q1 --args '{"emotion":"happy"}'
```

Q1 挥手后介绍：

```sh
prime-cli batch --model q1 --args '{"calls":[{"tool":"qiyuan_q1_native_action","args":{"action":"wave_hand"}},{"tool":"qiyuan_speak_text","args":{"text":"你好，我是启元 Q1。","gestures":false}}]}'
```

T1 对应组合在用户已确认本次现场条件后执行：

```sh
prime-cli batch --model t1 --args '{"calls":[{"tool":"qiyuan_native_action","args":{"action":"wave_hand","scene_clear":true}},{"tool":"qiyuan_speak_text","args":{"text":"你好，我是启元 T1。","gestures":false}}]}'
```

batch 最多 16 项，不支持嵌套；执行前校验全部参数与资源冲突，拒绝时整批不提交。兼容资源通常并行，原厂动作搭配语音会自动先等待动作完成；结果按输入顺序返回。**batch 不是通用顺序执行器或回滚事务**。两个讲话或两个身体动作不能通过 batch 排队；需要逐步执行时在 agent 流程中按回执调用，或使用强依赖的业务程序。

文字与文件朗读使用 `qiyuan_speak_text`，`text` / `file_path` 二选一。`gestures` 默认 true，T1 配一次 2024 讲话动作，Q1 从 A / B / C 随机选择；Q1 可设 `gesture_variant`。组合显式动作时关闭讲话默认动作，避免 motion 资源冲突。动作资源不可用时语音可继续，检查 `gestures` 回执。

预览、截图、停止本次 CLI 视频订阅：

```sh
prime-cli qiyuan_open_video_preview --model q1
prime-cli qiyuan_camera_snapshot --model q1 --args '{"output":"/绝对路径/snapshot.jpg"}'
prime-cli qiyuan_video_stop --model q1
```

读取 `qiyuan_get_camera_frame` 前先 `qiyuan_video_start`；最多采样 3 帧，不等于持续观察。预览、问候与虚拟摄像头共享本机上游，停止自己的订阅不会关闭其他消费者。

## 4. 输入、回执与执行边界

动态文本、用户文件名与业务数据先用 JSON 序列化，再通过 `--args-file request.json` 或 `--args-file -` 传入。不要将动态值拼成 shell 命令。参数校验采用严格对象，不接受未知字段。

| 输出 | agent 如何理解 |
| --- | --- |
| 工具成功 `{"ok":true,"result":…}`，退出 0 | 读取 result 中的 accepted、completion、gestures 等业务字段 |
| 失败 `{"ok":false,"error":…}`，退出 1 | 可能附 `issues` 或原始失败 `result`，报告实际原因 |
| batch 的 `result.results[]` | 按项检查 `ok`、`skipped`、原始 result；外层失败可能已有部分项执行 |
| 语音 `accepted=true` | 播报已受理，不能据此声称播放完成 |
| 问答 `result.answer` | 转写结果；`quick_reply` 表示快速反馈受理，不表示答对 |
| Session `RETURNED` | 请求回执返回，不等于实体任务完成 |
| UNKNOWN / 超时 / 断线 | 是否执行可能未知，保留 request_id，查询而不重发 |

普通工具回执是一个 JSON 对象，当前 CLI 以多行缩进输出；不要将每行当作独立事件。只有 `listen-voice` 是 JSON Lines 流，状态和错误写 stderr。

首次配置与认证完成后，沿用目标型号和文件建立一次常驻会话，之后复用。仅安装 / 升级 CLI 不连接机器人。session 查询示例：

```sh
prime-cli session request-status "实际request-id" --model q1 --settings "/绝对路径/config.json"
```

Q1 动作不要求人工确认上一任务，旧清理工具不是前置步骤。T1 变形只需 `target`，`scene_clear` 为兼容参数；其他 T1 动作按各自条件执行。身份、SN、原厂仲裁和未知结果不重发规则由 CLI 保留。停止工具不是硬件急停，拍摄画面不能自动代替现场授权。
