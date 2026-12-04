# 常驻会话 Q1 实机验证

日期：2026-11-13（Asia/Shanghai）。使用当前工作区源码和本机默认 Q1 配置，机器人为“启仔489”，SN 后四位 0489，固件 `qy2502_1_v2d1-soc0-v1.0.1.1-R-202610161740`。

本轮验证 SSH、远程 Agent、ROS 被动订阅和本机视频共享。未下发运动、变形、舵机、播报或语音激活命令；未保存视频画面或语音文本。

## 结果

| 项目 | 实测结果 |
| --- | --- |
| 真实连接与身份校验 | `session start` 成功，型号和 SN 匹配 |
| 多进程连续调用 | 5 个独立 Node CLI 依次执行 `check`，全部成功；单次 0.379～0.543 秒 |
| 多进程并发调用 | 4 个独立 Node CLI 同时执行 `check`，全部成功；单次 1.122～1.654 秒 |
| SSH 复用 | 整轮结束仍为同一个本地服务实例，`ssh_connect_count=1` |
| Agent 首次接入与复用 | 两次内部 `agent_status` 耗时分别为 4.083、0.010 秒，Agent 实例相同，`agent_attach_count=1` |
| ROS 节点复用 | 两次 `voice_open(activate=false)` 分别为 2.962、0.017 秒；`ros_init_count` 保持 1，逻辑订阅数由 1 增至 2 |
| 语音订阅清理 | 两个 `voice_close` 均成功，最终逻辑订阅数为 0 |
| 视频真实取流 | 1280×720，两个独立 HTTP MJPEG 消费者同时收到新帧 |
| CLI 停止隔离 | `qiyuan_video_stop` 后，A/B 帧计数均由 5 增至 23，订阅数仍为 2 |
| 单客户端退出隔离 | 关闭 A 后，B 帧计数由 23 增至 40，订阅数降为 1；没有重新建立上游连接 |
| 视频空闲回收 | 关闭所有测试消费者后，最终 `subscribers=0`、`state=stopped`、`online=false`；本地 Broker 留存供复用 |

视频 `upstream_connections` 是累计建连次数，包含空闲回收后的重开。本轮完整的双消费者隔离测试中，此计数始终为 3；不能把该字段解释为当前有 3 条并发上游连接。

## 查询延迟对照

对同一机器人分别启动 3 个独立 CLI 查询进程。旧模式使用 `PRIME_SESSION_MODE=legacy node bin/prime-cli.mjs check`，新模式使用默认的 `node bin/prime-cli.mjs check`。计时覆盖进程启动至退出，新模式使用已经就绪的常驻服务。

| 模式 | 第 1 次 | 第 2 次 | 第 3 次 | 中位数 |
| --- | --- | --- | --- | --- |
| 旧模式 | 2.253 秒 | 2.147 秒 | 2.651 秒 | 2.253 秒 |
| 常驻模式 | 0.461 秒 | 0.658 秒 | 0.853 秒 | 0.658 秒 |

本轮样本中位数下降约 71%，旧模式耗时约为新模式的 3.4 倍。这是少量顺序样本，包含网络和设备负载波动，不能视为稳定性能保证，也不代表运动执行耗时。

## 验证方式与结束状态

公开入口验证：`session start`、`check`、`session status`、`qiyuan_video_start`、`qiyuan_video_status`、`qiyuan_video_stop`。远程 Agent 验证使用内部 `sessionOperation` 的 `agent_status`、`voice_open`、`voice_close`，未新增或更改上层工具名。

视频通过两个独立 HTTP 连接访问 `/stream.mjpg`，持续计数帧，依次执行 CLI stop 和关闭 A，检查 B 仍收到新帧及累计上游建连计数不变。

结束时常驻 Session 和远程 Agent 保持就绪：`active_operations=0`、`active_channels=0`、`ssh_connect_count=1`、`agent_attach_count=1`、`ros_init_count=1`、逻辑语音订阅数为 0。视频上游已空闲回收。

同时修正视频工具描述，使其准确说明 stop 仅释放当前 CLI 的订阅。回归检查：Node 60 项、Python 56 项全部通过；`git -c core.whitespace=cr-at-eol diff --check` 通过。

## 尚未覆盖

T1 实机、实际语音识别内容、运动/变形/舵机、主动问答、MQTT、断网重连及长时间稳定性尚未验证。本轮未做进程崩溃或断网故障注入。

视频隔离结论限于同一电脑、同一个共享 Broker 的消费者。两台电脑或绕过 Broker 的其他客户端是否争用机器人 RTSP，仍需机器人端共享中继解决。
