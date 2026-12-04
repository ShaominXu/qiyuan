# Prime CLI 长期会话重构设计

状态：首版实现已落地，离线回归和 Q1 首轮实机验证完成；下文保留目标方案和后续阶段。设计日期：2026-11-12；验证更新：2026-11-13。基线：prime-cli 2.1.9。

当前实现：`components/session_service.py` 持有共享 SSH，`src/session/client.mjs` 与 Python client 自动发现/启动服务；具名操作在 SQLite 登记回执，崩溃后的未决操作不重发。`components/session_agent.py` 和长期 relay 复用 ROS context、clients、ASR subscription，并接入 Q1 ESR socket。媒体 Python 组件通过认证的通道租约借用同一 transport；本机视频单 reader、多消费者，暂停与关闭隔离。

与最终方案的差异：MQTT broker client 仍在单次 Node CLI 中管理，但 SSH transport 已复用；语音本地适配器仍有轻量 Python 启动。操作 id 暂用 UUIDv4，账本不自动删除旧 id，以避免 TTL 后重交被视为新动作。当前终态为 RETURNED 或 UNKNOWN，保留各能力原始 accepted/completed 字段；更细的队列状态、取消接口、账本压缩、ESR 版本升级协调和跨电脑视频 Relay 仍属于后续阶段。认证的内部 exec/SFTP 通道提供给本机组件兼容层，不暴露为机器人工具。

可用命令是 `session start/status/stop/request-status`；下文 `warmup` 等接口仍为目标设计。Q1 实机已验证跨 CLI SSH 复用、Agent 接入、ROS 被动订阅复用和本机视频消费者隔离；同一机器人的查询延迟对照已记录，见 [实机验证记录](session-hardware-validation-2026-11-13.md)。T1、断网重连、SSH detached 进程在连接中断后的存活和长期稳定性尚未实机验证，不能据首轮结果宣称完整验收达标。

[目标架构 SVG](cli-session-architecture.svg) · [当前架构 SVG](cli-architecture.svg)

建议把连接所有权从单次 CLI 调用移到本机常驻 Python Session Service，同时将 T1 ROS 服务客户端和 ASR 订阅移到机器人侧常驻 Agent。CLI 只负责解析命令、选择设备、调用本地接口和输出回执。同一配置连续调用时复用 SSH transport、ROS context、服务客户端和订阅；动态姿态和动作完成证据仍按请求核对。

## 1. 现有开销与重构边界

| 位置 | 当前行为 | 重构后的所有者 |
| --- | --- | --- |
| `src/q1/ssh-transport.mjs:12` | 每个 Node 进程启动自己的 Python worker，缓存仅在该进程内有效 | 本机 Session Service |
| `bin/prime-cli.mjs:170`、`src/q1/ssh-transport.mjs:76` | 命令结束关闭 worker；Node 退出也会 kill worker | CLI 结束只释放本次请求/订阅，不关闭共享 transport |
| `components/ssh_transport.py:50` | `_client` 在同一个 Python 进程内复用 | 移入常驻服务，每个设备配置一条主连接 |
| `src/q1/media-tools.mjs:25` | 每次运行本地组件都 spawn Python，组件可另建连接 | 高频功能走本地 API；持续媒体进程通过服务获取受控数据通道 |
| `components/native_transform.py:38`、`components/native_transform_remote.py:162` | 每次变形启动远程 Python，初始化 ROS 和 PlayAnimation client | 常驻 ROS Agent 复用 context/client；每次独立创建请求和日志游标 |
| `components/head_servo.py:35` | 每次头部操作初始化 ROS/SetServo client | 同一 ROS Agent |
| `components/listen_voice.py:12`、`components/listen_voice_remote.py:33` | 每次订阅启动远程进程和 ROS node | Agent 保持订阅，本机为各 CLI 分发事件 |
| `components/q1_esr_manager.py:32` | ESR 已经通过 Unix socket 保持常驻，但 manager/SSH 启动仍逐次发生 | 保留 ESR 服务；Agent 直接连接现有 socket |

SSH transport、SSH channel、ROS node 是三个不同的生命周期。复用 transport 仍允许建立短期 TCP/SFTP channel；逐次打开 channel 不应再触发 SSH 握手或 ROS 初始化。目标不是消除所有 RPC 往返，也不缓存真实动作状态来省时间。

## 2. 三层职责

### CLI 和客户端适配层

保留 `prime-cli` 命令、工具名、Zod 参数校验、JSON 回执和退出码。Node 使用 `src/session/client.mjs`，Python 组件使用 `components/session_client.py`；双方调用同一个本地 API。`list`、`describe`、`set` 保持离线，不启动会话服务。

每个调用生成唯一 UUIDv7 `request_id`，绑定 profile、配置指纹和截止时间。CLI 退出只断开本地客户端。取消走明确的操作取消接口；不通过 kill 共享进程实现。

### 本机 Python Session Service

推荐 Python，是因为现有认证、Paramiko、媒体和 Q1 原生组件主要在 Python 中。由服务直接持有 Paramiko，避免再增加 Node daemon → 临时 Python worker 的热路径。

每个配置 profile 启动一个独立服务进程，隔离现有 `suite_common` 的配置全局变量。它负责：

- 唯一 SSH transport、keepalive、身份校验、通道管理和连接代次。
- 请求登记、资源占用、远程回执关联、结果保存和订阅事件分发。
- 机器人 Agent 的部署、发现、连接、健康检测和版本匹配。
- 高频原生/RPC 功能的常驻执行；视频/音频等独立 worker 的数据通道租约。
- 有界队列、日志、指标、闲置回收，以及显式 start/status/stop。

连接恢复不能成为业务重试入口。Q1/T1 可以各有一个服务，同时工作；同一机器人的重复 profile 必须按设备身份共享动作锁，不能通过不同配置文件绕过资源互斥。

### 机器人 ROS Agent

Agent 在用户拥有的 `~/.prime-cli/runtime/agents/<controller-id>/` 下运行，通过 SSH 访问，不开放新的机器人 TCP 端口。首次使用 ROS 能力时启动，source ROS 环境一次，初始化一次 `rclpy.Context`、executor 和 node。

Agent 保持 PlayAnimation、SetServo、StartVoiceInteraction client 和 ASR subscription。各能力独立报告 ready/unavailable，普通状态 RPC 不必等待 ROS 全部初始化。ROS executor 独立线程运行；请求线程等 future，不能阻塞 ASR 回调，也不能在并发请求中重复 spin 同一个 node。

Q1 ESR 保持独立进程，避免原生 SDK 故障拖垮控制 Agent；通过它已有的 private Unix socket 调用。需补充 ESR status 的实例/代码版本信息，接入前核对所有权和版本，不能仅凭 socket 可连接就复用未知服务。ESR 保持就绪不代表持续采音，麦克风只在明确的问答窗口开启。

Agent 输出仅包含协议 JSONL；ROS/诊断日志走 stderr，避免破坏回执。请求上下文、future、日志游标和 source tag 每次新建；context/client/subscription 才是长期共享对象。

## 3. 发现、启动与复用

推荐本地使用 `127.0.0.1:<随机端口>` 的 HTTP JSON API，事件使用流式 NDJSON。macOS 和 Windows 共用协议，无需分别维护 Unix socket/named pipe 实现。

发现目录：`~/.prime-cli/sessions/<profile-id>/`，包含 manifest、启动锁、受限权限的认证文件、操作账本和滚动日志。manifest 记录 `pid`、随机 `instance_id`、协议版本、endpoint、配置指纹和启动时间；不能仅凭 PID 判定服务存活，必须完成认证健康检查。token 单独存储，不写日志/CLI 输出。macOS 目录 0700、文件 0600；Windows 设置当前用户 ACL。

配置指纹由规范化的 host/model/SN、SSH port/user/key path、认证版本、state/lock path 及影响行为的配置产生；不包含密钥或口令明文。源码/协议版本单独协商。profile-id 稳定，配置变化不能把旧服务当成新服务继续使用。

启动流程：

1. 客户端读取 manifest 并请求 health。健康且配置/协议匹配则直接复用。
2. 服务不存在时获取 OS 内核文件锁，再次检查，持锁完成 detached 启动与 ready 发布。多个并发 CLI 只能启动一个服务。
3. 服务以自己的 Python runtime 运行，stdio 不继承 CLI 管道；macOS 独立进程组，Windows 独立无窗口进程。原子发布 manifest。
4. 服务加载已保存认证，建立 transport，验证 host key、型号、SN，获取 robot boot id；然后进入 READY。认证失败进入 BLOCKED_AUTH，返回现有 auth 指引。
5. 首次 ROS 调用 ensure Agent。后续复用已有 Agent 和它的协议 channel。

发现失败后只能重试发现/连接。业务请求一旦进入 dispatch 流程，不能通过重新启动服务再次提交同一动作。

本地配置或认证改变时，旧服务停止接纳新的控制请求并 drain；新配置激活前等待旧代次退出或明确报告 busy。不能让两个连接代次同时控制同一个 profile。

## 4. 本地 API 与请求状态

以下均为拟议接口，尚未实现。每个接口验证本地 token、协议版本、profile/config fingerprint。服务根据 operation 自行判定读写和资源，不能信任调用者传入的 `read_only`。

| 接口 | 用途 |
| --- | --- |
| `GET /v1/health` | 实例、配置指纹、连接状态和协议；不建立 SSH |
| `GET /v1/session` | transport generation、boot id、Agent capabilities、租约和统计 |
| `POST /v1/operations` | 登记并提交具名 RPC/原生/问答操作，返回 request id 和状态 |
| `GET /v1/operations/<id>` | 查询正在执行或已经保存的回执 |
| `POST /v1/operations/<id>/cancel` | 取消尚未提交的操作；已提交操作按能力处理 |
| `GET /v1/operations/<id>/events` | 有序 NDJSON 状态、回执和语音事件 |
| `POST /v1/streams`、`DELETE /v1/streams/<id>` | 订阅租约的创建和释放 |
| `POST /v1/session/warmup` | 连接预热及指定 capability 的初始化，不发动作/语音、不采音 |
| `POST /v1/session/stop` | 拒绝新请求，安全 drain 后退出 |

请求示例：

```json
{
  "request_id": "<uuid>",
  "profile_id": "<profile>",
  "config_fingerprint": "<sha256>",
  "operation": "native_transform",
  "args": {"operation": "run", "target": "quadruped"},
  "timeout_ms": 120000
}
```

T1 变形不要求人工确认现场安全，`scene_clear` 仅兼容旧调用；变形附带的摄像头调整采用同一规则。身份、稳定状态、原厂仲裁及未知回执不重发检查继续生效，其他 T1 工具按各自条件执行。

服务接收后使用单调时钟建立截止时间；排队等待也计入预算，dispatch 前再次检查取消/截止时间和最新状态。排队不能无限延长动作的授权时间。

操作状态分为 `QUEUED → DISPATCHING → ACCEPTED → COMPLETED`，终态还包括 `REJECTED / FAILED / CANCELLED / UNKNOWN`。`ACCEPTED` 对于 TTS 等能力可作为本次 CLI 调用的有效终态，只有具备完成证据的能力才报告 COMPLETED。HTTP 202、本地入队、原厂受理与实体完成必须分开表达。

写操作在 dispatch 前持久化日志。进入 DISPATCHING 后断线或 daemon 崩溃，没有可信回执就标记 UNKNOWN；查询账本不能把它重新发送。重复 request id + 相同参数只返回原记录；同 id 不同参数拒绝。账本建议 SQLite/WAL，保存原始回执、payload hash、代次和阶段。默认至少保留 24 小时；不清理仍在执行/观察的操作。新建操作时检查 UUIDv7 时间戳，拒绝超过保留窗口或明显来自未来的 id，避免旧记录清理后把相同 id 当成新动作。重启恢复未决记录为 UNKNOWN。这个机制只能避免服务重复提交，不能宣称原厂接口具备 exactly-once。

Node 适配层将远端受理/完成结果映射回现有 `{ok,result}` 输出，不把本地入队直接映射为工具成功。断线错误也返回 request id，方便另一次 CLI 查询。

## 5. SSH 与远程 Agent 的生命周期

Session 状态：`STOPPED → STARTING → CONNECTING → VERIFYING → READY`；网络失败进入 `RECONNECTING`，身份/host key/认证失败进入 `BLOCKED_AUTH`。退出走 `DRAINING → STOPPED`。Agent 能力另外记录 `ABSENT / STARTING / READY / UNAVAILABLE / FAILED`，避免 ROS 故障阻塞普通 RPC。

建议初始参数：SSH keepalive 10 秒；应用健康探测 15 秒；网络重连 1/2/4/8/15 秒加 jitter；本机闲置 30 分钟回收，可配置。存在运行中操作、活跃订阅或媒体租约时不计为闲置。后台探测不能永久刷新业务 idle timer。参数需用实机数据调整。

Agent 首次由服务通过受控 SFTP 原子部署，文件有 ownership marker、代码 hash 和协议版本；启动采用机器人侧内核锁。运行于独立进程，监听 private Unix socket。服务通过一条长期 SSH exec relay channel 连接这个 socket；relay 只转发 JSONL，不初始化 ROS。SSH 重连时重新打开 relay 并 attach 健康 Agent，机器人重启或 Agent 真正退出时才重建节点。实现需验证目标 SSH 服务允许 detached 进程和这一路 relay；失败应报告 capability unavailable。

Agent 的 controller-id 来自持久的本机/profile 标识；不同控制端不能复用未知 Agent。多台电脑仍需遵守原厂控制源仲裁，单机 daemon 不能提供跨电脑互斥。

协议 hello 包含 `protocol_version / code_hash / boot_id / agent_instance_id / capabilities`，JSONL 消息含 request id、connection generation 和事件序号。重连增加 generation，旧代次消息只能归档对应的旧操作，不能满足新请求。

重连后重核对 host key、型号/SN、boot id 和 Agent 版本；boot id 或 Agent instance 改变时清空能力缓存和订阅游标。对已提交请求只恢复观察、查询已有记录；没有证据时维持 UNKNOWN。T1 联动变形受理后，不能因为通道丢失转去补发身体或独立 servo 请求。

Agent 失去所有连接后进入 idle，完成有界的在途回执观察，关闭采音/本控制端速度流，再按闲置期限退出。默认退出不删除已安装 ESR 文件；显式 `cleanup-voice` 负责 ESR 清理。软件停止或发送零速度均不表示硬件急停或实物已经停止。

## 6. 并发、事件和媒体

SSH transport 可承载多个 channel，但远程协议 channel 的写入由单一 writer 串行化，reader 按 request id 分发。连接握手也只允许一个任务执行。读请求有有界并发；motion、speaker、microphone、screen 等写资源由服务统一仲裁。兼容既有 motion lock，Q1 已提交历史记录只供诊断，不新增要求人工确认上一动作的门槛。

资源占用属于 operation/lease，不能属于 HTTP 连接。CLI 超时/退出后，已提交操作继续有界观察并保存回执；资源按原厂完成/失败或能力专门规则释放。未知动作结果不能被当成 completed，下一次新请求仍按现有原厂状态检查和仲裁执行。

ASR 订阅保持常驻但默认不缓存旧语音作为新回答。每个问答分配 capture id、起始事件游标和明确 activation barrier；T1 从 StartVoiceInteraction 受理后开始本次窗口，Q1 从 ESR capture 开始。中间/最终事件分别按现有 collect_all 语义输出，保留问题回声过滤。T1 原厂消息没有本方案的 capture id，Agent 标记只能表明事件落在哪个本地采集窗口，不能证明来自哪一个外部控制端；需要独占本机问答资源并继续原厂仲裁，不能宣称跨控制端的绝对语音归属。

事件带 `agent_instance_id + sequence + capture_id`。每个客户端有有界缓冲，慢消费者返回 overflow 或 stream_gap，不阻塞 ROS executor。重连允许恢复只读订阅并告知间隙，不能自动重新播报问题、开启第二次采音或把上一轮答案给下一轮。

视频/音频 worker 可以保持独立进程，避免解码阻塞控制服务。它们必须改为服务 API/受控 tunnel lease，不能继续调用 `credentials._connect()` 自建 SSH。RPC/操作使用有 token 的本地 API；媒体数据端口只绑定 loopback，按租约管理并限制目标为 2554/6001。MQTT 迁移目标是服务持有常驻 broker client，Node 提交有界速度操作；零速度、ownership 和释放流程迁入服务，客户端租约失联时停止发送非零速度。临时 loopback 转发可用于迁移阶段，但不得绕过统一写操作登记与资源仲裁。

SFTP 每次可打开新 channel，使用相同 transport；API 只接受受控媒体上传/组件部署目的，不暴露任意 shell 或任意目标端口。重复 Python 组件启动可在阶段一暂留，最终高频控制/问答不再 spawn 本地 Python。

### 视频：单一上游取流，多客户端分发

仅复用 SSH transport 不解决 RTSP 视频源的独占：同一 transport 下两个 channel 如果分别建立 RTSP 会话，仍可能争用原厂摄像头。必须将视频上游的所有权单独管理。

当前 `components/robot-live-viewer/server.py` 已经使用一个 CameraFeed / PyAV reader，将同一份最新 JPEG 分发到 `/stream.mjpg` 和 `/frame.jpg`，本地多个读者不需要各连一次机器人。但 `/api/stop` 调用全局 `feed.stop()`，一个预览客户端暂停会影响其他预览、问候和虚拟摄像头；`video_control.py` 的发现与锁还依赖 profile 的 state/port，不同 profile 或不同电脑可能各起 reader。新设计不能沿用这种全局暂停语义。

同一电脑上的目标路径：

```text
机器人摄像头 → 唯一 RTSP reader / Media Broker
                         ├─ 预览 A 的视频订阅
                         ├─ 预览 B 的视频订阅
                         ├─ 截图 / 视觉分析
                         └─ 自动问候 / OBS 虚拟摄像头
```

- Media Broker 按已验证的物理设备身份（host key + model/SN）和 camera/source-id 做单实例发现与内核锁，不能以 CLI、profile、项目目录或本地 HTTP 端口做取流唯一键。同设备不同 profile 的 Session Service attach 这个共享 Broker；只有选定的 transport owner 提供上游 channel，其他服务不能再创建 RTSP reader。owner 被 stop 时，有消费者就返回 busy 或 drain，不能顺手切断共享视频。
- 每个消费者拥有独立 lease/subscription，按权限读取本地帧/流，禁止直接获取机器人 RTSP tunnel 并另开播放器。第一次订阅创建上游；后续订阅只 attach，重复 start 幂等。拟议接口为 `POST /v1/video/subscriptions`、`DELETE /v1/video/subscriptions/<id>` 和该 subscription 的 status/stream/frame；现有客户端通过适配层迁移。
- 页面暂停只暂停该页面渲染或释放该页面 lease，关窗口/Ctrl+C/停止问候/停止 OBS 只释放自己的 lease。旧 `/api/stop`、`video_stop` 在多订阅场景必须改为调用方释放语义；全局 source stop 独立为显式管理操作，存在其他消费者时返回 busy。
- 最后一个 lease 释放后保留建议 15 秒的 idle grace，避免频繁开关；到期才关闭唯一上游。断线重连由 Broker 单独执行，禁止每个订阅各自重连机器人。慢客户端只取最新帧/丢旧帧，使用独立有界缓冲，不持锁等待网络写入，也不拖慢摄像头 reader。
- 分辨率、码率或原始/旋转画面需求不能隐式新建上游。优先在本机做派生流；需要改变上游配置时使用显式协商，不能影响其他消费者而不告知。帧带 source-instance/sequence/received_at，断流报告 unavailable/gap，不能用旧帧伪装在线。

这套本地 Broker 只保证同一电脑、已接入该服务的消费者共享视频。两台电脑各运行自己的 Broker，或外部 App 绕过它直连原厂 RTSP，仍可能争用摄像头。如果产品要求跨电脑同时观看，范围必须扩展为机器人侧或公共网关的共享 Video Relay：唯一连接原厂 RTSP，再通过每台电脑各自已认证的 SSH channel 分发。它应按设备/camera 全局单实例部署，与按 controller-id 隔离的 ROS Agent 分开；需要另行验证编码转发、多读者、带宽/CPU和租户权限。当前提案的单机 Session Service 不能宣称解决这类外部直连冲突。

视频共享是阶段 C 的硬条件。验收需同时启动两个预览、截图、自动问候和 OBS，观察原厂 RTSP 会话数始终为 1；暂停/关闭任意一个消费者不影响其他消费者，最后一个退出才在 grace 后回收。还需覆盖不同 profile 同设备、并发首次订阅、慢读者和上游断线恢复。

## 7. 可缓存与每次必须检查的内容

| 可以复用或缓存 | 失效条件 / 仍要每次检查 |
| --- | --- |
| 已认证 transport、ROS context/client、ASR subscription | SSH/Agent 故障、配置/认证变化、机器人 boot id 变化 |
| 原厂静态动作结构、消息类型和讲话资源元数据 | boot id、固件/资源 hash、活动 MC 机型或配置变化；写操作前验证资源仍匹配 |
| DDS discovery 的就绪状态 | service readiness 变化；实际调用失败不能自动 replay |
| 本次已登记请求的回执 | 按 request id 查询；受理不表示实体完成 |

身体姿态、动作忙闲、控制来源、音量/静音、真实画面新鲜度、日志游标和动作完成证据不跨请求缓存。心跳不能替代写操作前的业务状态核对。

## 8. 分阶段实现与代码落点

| 阶段 | 拟议代码变更 | 本阶段交付边界 |
| --- | --- | --- |
| A：跨 CLI SSH 复用 | 新增 `src/session/client.mjs`、`components/session_service.py`、`components/session_client.py`；改 `ssh-transport.mjs`、`robot-rpc.mjs` 和 CLI cleanup；抽出 transport owner；增加 session start/status/stop | 连续 Node 调用复用一个服务与 transport；写 RPC 走具名 operation 登记；尚不宣称已解决远程 ROS 初始化或所有媒体独立连接 |
| B：节点复用 | 新增 `components/session_agent_remote.py` 和协议/relay；将 native transform、head servo、listen voice 拆成接收共享 runtime 的 operation；接入现有 ESR socket | 多次 T1 transform/servo/ASR 调用复用 ROS；Q1 问答复用 Agent/ESR；热路径不再运行逐次 ROS launcher |
| C：所有传输入口归一 | 改 `media-tools.mjs`、`microphone-asr.mjs`、Python native/media/credentials.connection 调用；迁移 MQTT；共享 Media Broker 单路取流、多客户端租约与独立暂停 | 普通控制、问答、视频和音频统一使用服务；同机同摄像头只有一个 RTSP 上游 |
| D：验收与切换 | 冷/热性能、故障注入、Q1/T1 实机验证；更新 README/工具文档；开启默认 session 模式 | 满足性能与故障语义后再切换默认行为 |

保留旧实现作为显式兼容模式，不能在新通道发生 UNKNOWN 时自动退回旧实现重发。先接入低风险只读查询，再启用写操作。代码版本升级先 drain，再切换 Agent hash；不热替换执行中的 context。

拟议命令（当前未实现）：

```sh
prime-cli session start --model t1 --warmup control,asr
prime-cli session status --model t1
prime-cli session request-status <request-id> --model t1
prime-cli session stop --model t1
```

`start` 可提前预热；普通工具自动 ensure，无需每次手动 start。默认 `stop` 遇到活跃动作/媒体返回 busy 或等待有界 drain，不直接切断在途任务。

## 9. 验收标准

先测量现状，按同一机器人、网络和能力分别记录冷启动与热调用。此次仅完成设计，尚无实机延迟数据，不承诺毫秒级调用。业务播放、动画时长和真实采音窗口从初始化耗时中分开统计。

必须覆盖以下有意义的行为测试：

- 两个独立 CLI 进程连续调用和 10 个并发冷启动，只出现一个 daemon/SSH 握手；CLI 退出后 transport 仍存活。
- 连续 ROS 操作的 `ros_init_count`、node/client 创建次数不增长；Q1 ESR capture 不重复初始化引擎。
- Q1/T1 配置隔离；同设备不同 profile 无法绕过动作互斥；配置改变、认证撤销、host key 改变和 PID/manifest 过期正确处理。
- dispatch 前断线、dispatch 后丢回执、Agent 崩溃、本机 daemon 崩溃、机器人重启：没有自动重复动作；未决状态和回执可查询。
- 动作、语音、预览并行时无全局阻塞；ASR 事件不串问答、不回放历史；慢消费者/重连间隙可观测。
- 客户端取消、租约过期、闲置回收和显式 stop 不误杀其他客户端任务；MQTT 失联处理释放本控制端并保留结果不确定性。
- 两个预览 + 截图 + 问候 + OBS 同时消费，只建立一个 RTSP 上游；不同 profile 仍共享，任一消费者暂停/退出不影响其他消费者，最后一个释放后才回收。
- macOS/Windows detached 生命周期、启动锁、token/ACL 和退出清理；最终迁移路径不能偷偷调用独立 `credentials._connect()`。

指标：`daemon_start_count / ssh_connect_count / ssh_reconnect_count / ros_init_count / agent_restart_count / active_channels / active_leases / unknown_requests`；分段耗时记录 `cli_start / ipc_attach / queue_wait / ssh_connect / agent_prepare / rpc_roundtrip / receipt_wait / completion_wait`，按冷/热输出 p50/p95。

验收硬条件是热调用的 SSH 握手和 ROS 初始化次数为零，服务与节点跨 CLI 进程复用。绝对延迟预算在实机基线后确定。

本提案建议按 A → B → C → D 推进。A 和 B 是解决当前问题的最小主体；C 完成后才能宣称全 CLI 使用统一长期会话。
