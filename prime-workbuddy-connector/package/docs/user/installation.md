# 用户安装文档：连接启元 Q1 / T1

[项目首页](../../README.md) · [文档总览](../README.md) · [完整工具清单](../工具清单.md)

本指南适用于 2.1.17 的 Prime CLI 和配套 skill。你可以让 WorkBuddy 通过技能操作机器人，也可以在本机终端使用 CLI。安装、技能导入和机器人配置是三个独立步骤。

![安装与连接流程](../images/installation-flow.svg)

## 1. 准备电脑、文件与机器人信息

| 项目 | 要求 |
| --- | --- |
| 电脑 | macOS 14+（Apple Silicon / Intel）或 Windows x64；当前实机运行不支持 Linux |
| Node.js | 22 或更新版本，含 npm，可从 [Node.js 官网](https://nodejs.org/)安装 |
| 网络 | 电脑可访问机器人 IPv4 / SSH，首次 setup 可联网下载 Python 与依赖 |
| 机器人信息 | 型号 Q1 / T1、IPv4、序列号 SN、本机 SSH 私钥绝对路径 |
| 默认 SSH 参数 | 用户 `run`，端口 22；管理员提供了其他值时使用实际值 |

从项目 [GitLab Releases](https://code.iqiyuan-robot.com/luyukai/prime-cli/-/releases)获取安装文件；私有项目需要登录并拥有下载权限。推荐 WorkBuddy 用户下载连接器 ZIP 并解压：

```text
prime-workbuddy-connector-2.1.17.zip
└── prime-workbuddy-connector/
    ├── prime-cli-2.1.17.tgz
    ├── skill.zip
    └── WorkBuddy 连接启元 Q1 和 T1 新手指南.pdf
```

`.tgz` 给 npm 安装 CLI，`skill.zip` 给宿主导入技能，不能互换。连接器 ZIP 需要解压；其中的 skill ZIP 通过技能导入入口保持完整。单独获取 CLI `.tgz` 也可安装。

私钥路径指向本机私钥文件，不能填 `.pub` 公钥、整个 SSH 命令或私钥正文。口令只在本机交互终端输入，不发送到聊天。

## 2. 安装 CLI

进入包含 `.tgz` 的目录，使用实际下载版本的文件名：

```sh
npm install -g --ignore-scripts ./prime-cli-2.1.17.tgz
```

Windows PowerShell 也可使用同一命令，或填写带引号的完整路径。安装退出码为 0 表示 npm 安装成功；仅安装不需要连接机器人。npm 依赖和首次 setup 下载交给安装程序，无需手工安装 Python。

从可信源码安装的用户可在源码根目录运行 `npm ci --ignore-scripts`、`npm pack`，然后安装生成的 `.tgz`。包不发布到公共 npm registry，不应假定裸 `npm install -g prime-cli` 能获取此项目。

如果后续报“找不到 prime-cli”，运行 `npm prefix -g` 定位全局目录：macOS 命令在该目录的 `bin/prime-cli`，Windows 为该目录下的 `prime-cli.cmd`。修正 PATH 或使用绝对路径；源码目录也可使用 `node bin/prime-cli.mjs`。

## 3. 安装 WorkBuddy skill

通过 WorkBuddy 的技能导入入口导入完整 `skill.zip`，安装后加载 `prime-cli`。保留 ZIP 中 `prime-cli/SKILL.md` 与 `references/` 的目录结构；不要仅上传一个 `SKILL.md`。如果宿主只支持目录导入，解压后选择包含这些文件的完整目录。

需要将 npm 包内的主技能和 Q1 能力技能复制到当前 WorkBuddy 用户目录时，也可以使用：

```sh
prime-cli install-skill
```

目标为 `~/.workbuddy/skills`。更新时会备份有改动的同名技能目录，保留用户添加的文件，无变化则跳过。另一用户环境可用 `--profile "/用户目录绝对路径"`。选择一种安装方式，完成后重新加载技能。

WorkBuddy 需具备在这台电脑执行终端和读文件的能力；其他 agent 使用各自的技能导入方式。CLI 无需注册 MCP 服务。

![WorkBuddy 附件与本机执行入口示意（旧版截图）](../images/workbuddy-q1-install.png)

此图是旧版界面参考，显示的附件名不代表当前导入规范；当前应导入完整 `skill.zip`，CLI 则使用实际版本 `.tgz`。

可在导入技能后向 WorkBuddy 发送：

> 请安装我提供的可信 Prime CLI 安装包并加载 prime-cli 技能，然后帮我连接机器人。首次连接请确认型号是 Q1 还是 T1，并一次询问缺少的 IPv4、SN 和本机私钥路径。只使用对应的 Prime CLI 配置或我明确提供的文件。配置与认证成功后，以同一型号和配置建立常驻 SSH 会话，保留连接并做一次只读检查。

## 4. 配置与认证机器人

在本机交互终端运行以下其中一条，根据目标型号选择：

```sh
prime-cli setup --model q1
prime-cli setup --model t1
```

CLI 询问机器人信息。Q1 默认通常写入 `~/.prime-cli/config.json`，T1 写入 `~/.prime-cli/t1.json`。有多台设备时建议显式指定不同的 `--settings` 文件，并在后续命令持续使用同一文件。

macOS 显式配置 Q1 示例（`192.0.2.10` 是占位地址，替换所有设备信息）：

```sh
prime-cli setup --model q1 --host 192.0.2.10 --serial "实际SN" --ssh-key-file "/绝对路径/robot-key" --settings "$HOME/.prime-cli/config.json"
```

Windows PowerShell：

```powershell
prime-cli setup --model q1 --host 192.0.2.10 --serial "实际SN" --ssh-key-file "C:\Users\你的用户名\robot-key" --settings "$HOME\.prime-cli\config.json"
```

T1 将型号替换为 `t1`，配置文件改为 `t1.json`。自定义用户或端口添加 `--ssh-user USER`、`--ssh-port PORT`。

首次 setup 通过随包 uv 准备固定 CPython 3.12.14 与组件依赖，运行时放在 `~/.prime-cli/runtime/`。需要网络，下载完成后会复用环境；不要从其他电脑复制虚拟环境或手工修改 `python_path`。

setup 会自动认证：首次采用收到的 SSH 主机公钥，私钥登录与实机型号 / SN 校验成功后保存指纹；后续指纹变化会拒绝连接。首次信任依赖你提供的目标地址。若加密私钥需要口令，按提示在本机交互终端运行：

```sh
prime-cli auth --model q1 --settings /绝对路径/config.json
```

独立私钥解锁口令使用 `--separate-passphrase`。无口令私钥一般无需这一步；自动认证需要重试时使用 `auth --auto`，认证状态可用 `auth --status` 查询。

## 5. 建立会话并检查连接

配置与认证成功后，按目标型号和同一配置建立一次会话。macOS Q1 示例：

```sh
prime-cli session start --model q1 --settings "$HOME/.prime-cli/config.json"
prime-cli check --model q1 --settings "$HOME/.prime-cli/config.json"
```

Windows 将路径改为 `"$HOME\.prime-cli\config.json"`。T1 使用 `--model t1` 与 `t1.json`。

`session start` 回执 `ok=true`、`state=READY` 表示常驻 SSH 已就绪；机器人侧 Agent / ROS 在第一次需要时初始化。`check` 通过 SSH 核对型号与 SN，展示固件信息，不代表每项机器人能力都已验证。

CLI 退出后连接保留，普通工具调用自动复用，无需逐条 start / stop。默认闲置 30 分钟回收，有活跃操作或媒体通道时保留。`session stop` 返回 busy 时先处理原任务，不直接杀共享进程。

## 6. 开始使用

连接后可向已加载技能的 WorkBuddy 请求“查询机器人状态”“介绍自己”“挥手后介绍自己”或“打开摄像头预览”。终端用户可查看当前型号工具和参数：

```sh
prime-cli list --model q1
prime-cli describe qiyuan_speak_text --model q1
prime-cli qiyuan_get_robot_state --model q1
```

以下讲话示例关闭默认讲话动作。macOS / POSIX shell：

```sh
prime-cli qiyuan_speak_text --model q1 --args '{"text":"你好，我是启元机器人。","gestures":false}'
```

Windows PowerShell 与动态文本推荐使用 UTF-8 JSON 文件，避免 shell 引号差异：

```powershell
$primeRequest = @{text = "你好，我是启元机器人。"; gestures = $false} | ConvertTo-Json
[System.IO.File]::WriteAllText((Join-Path $PWD "request.json"), $primeRequest, [System.Text.UTF8Encoding]::new($false))
prime-cli qiyuan_speak_text --model q1 --args-file ./request.json
```

工具调用向 stdout 输出一个 JSON 对象。外层 `ok=true` 与退出 0 说明调用成功；语音入队仅为受理，不能据此认定实体播放结束。失败退出 1，读取 `error`、`issues` 和可能存在的内部 `result`；batch 还需逐项检查回执。CLI 的普通 JSON 是多行缩进格式；`listen-voice` 才是每行一个事件。

TTS 默认带一次原厂讲话动作。用户只要语音时设置 `gestures=false`；Q1 可通过 `gesture_variant` 选择 A / B / C。显式挥手与介绍组合通过 batch，讲话项应关闭默认动作；具体示例见[弱依赖调用指南](../developer/skills/weak-dependency.md)。T1 挥手等动作需要用户确认本次范围无人且无遮挡；Q1 动作和 T1 普通双足 / 四足变形不要求此人工确认。

T1 变形参数只需 `{"target":"biped"}` 或 `{"target":"quadruped"}`，`with_camera` 默认 true。CLI 保留身份、稳定状态和原厂仲裁；不要在结果未知时补发变形或舵机请求。

## 7. 切换设备、更换 IP 与升级

切换默认型号只修改本机偏好，不连接或配置另一台机器人：

```sh
prime-cli set t1
prime-cli check --model t1
prime-cli set q1
```

首次配置新型号仍需 setup；`set auto` 恢复按配置识别。单次调用用 `--model`，多设备用 `--settings`。显式型号与文件不一致会报错。未显式指定时 CLI 还兼容旧 Prime MCP 配置；新安装建议固定自己的 `.prime-cli` 配置路径。

同一机器人更换 IP 时，使用原文件更新，CLI 沿用型号、SN 和认证状态，核对指纹与实机身份：

```sh
prime-cli setup --host 192.0.2.20 --settings /绝对路径/config.json
```

升级时下载新版 `.tgz`，用同一 npm 安装命令替换；需要新版技能行为时也重新导入配套 `skill.zip` 并重新加载。仅升级 CLI 不更新已加载技能，也不需要重新采集设备信息或自动连接机器人。

后续调用若提示 Session 配置 / 代码变化，使用原配置查询状态，待在途任务结束或释放自己的媒体消费者后 `session stop`，再重新调用。不要反复安装来解决会话占用。

## 8. 常见问题

| 错误 / 现象 | 处理 |
| --- | --- |
| Node / npm 不可用或版本过低 | 安装 Node.js 22+，重新打开终端后继续安装 |
| `Settings not found` | 对目标设备运行 setup，后续沿用同一配置路径 |
| 密钥不可读、是 `.pub` 或缺少路径 | 使用管理员提供的本机私钥文件；需要口令时用交互 auth |
| SN / 型号 / 主机指纹不匹配 | 核对目标设备与配置，不删除记录绕过身份校验 |
| Python 下载 / 依赖准备失败 | 按当前日志修复网络、平台或依赖问题，再运行 setup 复用缓存 |
| skill 找不到 references | 重新导入完整 ZIP 或目录并加载技能 |
| batch 资源冲突 | 检查两个讲话 / 动作是否冲突；显式动作组合的讲话设置 gestures=false |
| 视频 connecting 或没有新鲜帧 | 用 video_status 查看当前错误；开始回执不等于取流成功，不反复 start |
| 停止视频后其他窗口仍播放 | 本机消费者隔离的预期行为，只停止用户指定的任务 |
| 超时 / 断线 / UNKNOWN | 保存 request_id，按原配置查询账本，不重发原写请求 |

结果未知时：

```sh
prime-cli session request-status "实际request-id" --settings /绝对路径/config.json
```

`RETURNED` 表示已返回请求回执，`UNKNOWN` 不证明操作没有发生；无记录也不能直接作为重发依据。更多错误处理见主技能的[异常处理](../../skills/prime-cli/references/troubleshooting.md)。

固件版本仅用于诊断与协议选择，接口是否支持由实机资源和状态判断。停止工具不替代硬件急停。当前公开记录包含 Q1 首轮 SSH / ROS 订阅 / 视频共享验证；T1 与长期稳定性等仍有未验证范围，见[实机验证记录](../session-hardware-validation-2026-11-13.md)。
