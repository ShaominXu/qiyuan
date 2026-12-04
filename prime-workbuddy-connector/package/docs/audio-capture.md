# T1 音频回传扩展

从 Prime CLI 2.1.12-b.1 本地扩展选择性迁移到当前 main（基线 2.1.17）。保留主线 Node API、常驻会话、动作和屏幕功能；不回退主线版本。按扬声器回采映射采集，不主动选择现场麦克风；硬件通道是否存在环境串音需现场核实，不承诺仅包含 TTS。

## 接口

所有命令显式使用 `--model t1`，以及现有的 `--settings` 配置文件。

- `qiyuan_audio_capture_check`：只读检查采集工具、PulseAudio 源及通道映射。不启动录音。
- `qiyuan_audio_capture_start`：启动扬声器回采，返回 `stream_url` 和 `online`。无需选择采集源；`gain` 为 0.1～10，默认 1，仅影响回传音频。
- `qiyuan_audio_capture_status`：查询运行状态、音频新鲜度、峰值、回传字节数及 OBS 地址。
- `qiyuan_audio_capture_stop`：停止当前配置的回传，释放 SSH 采集通道。

Windows 上把参数写入 UTF-8 JSON 文件，使用 `--args-file`，例如：

```json
{"gain":1}
```

```text
prime-cli qiyuan_audio_capture_start --model t1 --settings C:/Users/User/.prime-cli/t1.json --args-file C:/path/audio-request.json
prime-cli qiyuan_audio_capture_status --model t1 --settings C:/Users/User/.prime-cli/t1.json
prime-cli qiyuan_audio_capture_stop --model t1 --settings C:/Users/User/.prime-cli/t1.json
```

启动成功不等于收到音频。只有 `online=true`、`state=streaming` 且字节数持续增加，才表示已经收到新鲜的 PCM 数据。静音也会产生 PCM 数据；需观察 `peak` 或实听判断声音内容。

## 采集通道

机器人端通过已认证 SSH，在内存中运行短期 Python 采集包装器，调用已有 `pactl` 和 `parec`。不开放 PulseAudio TCP，不安装服务，不修改系统音量，不保存录音。断开 SSH 输入通道后终止所属 parec 子进程。缺少工具时返回错误，不自动安装。

按照所提供 T1 SDK 的 `record_audio.py`：内置 aw89403 是 8 通道、48 kHz。仅取第 1、2 扬声器回采通道混合，丢弃第 3～8 通道的现场麦克风数据；没有内置回采时，尝试现有 PulseAudio monitor 源。没有回采源时报错，绝不退回现场麦克风。回采可能包含机器人播放的音乐等其他扬声器声音，不承诺只包含 TTS。不能保证所有固件、外置声卡或原生 TTS 路由都有可用扬声器回采，须实机验证。

## OBS 接入

1. CLI 启动后，通过 status 获得 `stream_url`，等待 `online=true`。
2. OBS 中添加“媒体源”，关闭“本地文件”，把 `stream_url` 填入“输入”。使用 FFmpeg 自动识别 WAV。
3. 不启用媒体源循环。网络缓冲先从约 100～300 ms 试起；输入格式如需手填则填 `wav`。
4. 在混音器确认音频电平；视频使用之前的 OBS Virtual Camera 来源。必要时在高级音频属性中调整同步偏移，实测后保存。
5. 使用机器人回传时，避免把电脑麦克风和同一机器人声音重复混入，产生回声或叠音。停止回传后 OBS 媒体源会结束；重新启动采集后需刷新媒体源地址。

OBS 虚拟摄像头本身仍只有视频。OBS 可以把摄像头画面和媒体源音频合成推流；若另一个直播软件只接收 OBS Virtual Camera，还需单独接收音频。此扩展不安装虚拟声卡，也不把 PCM 伪装成 Windows 麦克风设备。

音频地址仅绑定 127.0.0.1，使用随机令牌；请保留在本机。缓冲有固定上限，断线丢弃旧音频，状态明确显示 reconnecting，不自动重播语音。音画走不同链路，不保证天然同步。

## 当前验证范围

离线覆盖通道选择、样本分片、增益限幅、内存上限、认证/Host 校验、断开清理及 FFmpeg/PyAV 对实时 HTTP WAV 的解码。

此次迁移仅执行离线回归，未连接机器人或 OBS。机器人采集、回采内容、与原生语音服务并行、OBS 实际收音和音画同步仍须实机验收。不可把离线通过描述为真机成功。

## 运行中增益和电平诊断

`qiyuan_audio_capture_set_gain`：参数 `{"gain":1.5}`，范围 0.1～10。只调整已运行回传的电脑端软件增益，不重启进程、不改变音频 URL、不改变实体扬声器音量。未运行时报错，不隐式启动。批次中与 start/stop 使用同一 audioCapture 写资源互斥。

status 新增 `peak_dbfs`（静音时 null）、`clipped_fraction`（最近 PCM 块削波样本占比）、`capture_scope=speaker_loopback`、`isolated_tts=false`。旧调用保持兼容。增益过大可能削波，应结合电平调节。

主播人声的采集、OBS 混音、VB-CABLE 路由由独立 prime-live 1.2.0 管理，不加入机器人 CLI。b 版不会采集电脑麦克风，不自动启动推流。

## Node.js API 与 Windows 虚拟摄像头

五项 `qiyuan_audio_capture_*` 工具仅为 T1 注册，也可通过 `createClient({model:'t1', settings:PATH})` 返回的同名函数调用；Q1 不开放这些工具。TypeScript 工具名同步更新，T1 工具总数由 44 增至 49。

同时迁移 b.1 的 Windows 旧虚拟摄像头会话状态修复：本机控制连接等待由 2 秒延长为 4 秒，让系统返回连接拒绝。真实超时仍报状态未知，身份不匹配仍拒绝；不据此重试启动。

## 从 main 迁移与验证（2026-11-17）

本功能分支从 `origin/main` 的 `26f2bf1` 建立，具有共同祖先。只迁移采集模块、工具注册、batch 资源互斥、TypeScript 名称、打包文档、虚拟摄像头状态修复及对应测试；不导入旧版快照的 CLI、SSH、会话、动作或屏幕实现，不调整主线发布版本。

Windows x64、Node.js 22.22.2 下，音频扩展、Node API 和 batch 相关 21 项 Node 检查全部通过。Python 3.13 隔离环境下预加载 Paramiko 后，采集、播放预检和虚拟摄像头状态相关 19 项检查全部通过。

全量 Node 检查为 103 通过、6 失败、2 跳过；6 项失败均已在未修改的 main 相同测试中复现，涉及 Windows ESM 绝对路径、技能文件安装和创建符号链接权限。全量 Python 检查执行 135 项，出现 3 个失败、17 个错误和 1 个跳过；未修改 main 执行 120 项，出现相同失败/错误项和相同跳过数，涉及测试中的原生模块重复加载及 Windows 会话 fixture 路径/进程清理。本次未将这些主线测试问题混入音频功能改动，不能将本机全量检查描述为全部通过。

离线结果不构成机器人音频、OBS 实际收音或音画同步的实机验收。
