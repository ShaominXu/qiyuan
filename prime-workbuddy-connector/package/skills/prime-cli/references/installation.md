# 安装与配置

本文件用于安装或升级 CLI、首次连接、更换设备地址、安装技能。普通工具调用见 [使用说明](usage.md)，错误排查见 [异常处理](troubleshooting.md)。

## 安装或升级 CLI

默认采用最短安装路线：已知可信 `.tgz` 安装包的本机路径时，立即执行一次安装命令；退出码为 0 就报告安装完成并结束，不附加验收步骤。

```sh
npm install -g --ignore-scripts --no-audit --no-fund "/绝对路径/prime-cli-2.1.17.tgz"
```

不要把下列操作加入正常安装流程：

- 安装前运行 node/npm/CLI 版本探测、which/where、npm prefix、全盘搜索或读取源码。
- 解包或遍历安装包、计算哈希、扫描目录、审计依赖、检查系统架构或 Python 环境。
- 查询机器人身份、连接网络、读取认证信息、检查或启停 Session。
- 安装后运行 --version、list、describe、check、测试套件或重复安装。

依赖解析交给 npm，机器人运行环境交给后续 setup。用户明确要求校验、验收或修复实际错误时，才执行对应的最少必要检查。包路径无效时只处理该路径，不扩展到环境排查；无法从已知附件获取路径时，请用户提供有效路径。仅提供可信源码时，在源码根目录用一次 `npm pack` 生成安装包后安装，不额外做发布检查。

以安装命令退出状态判断结果，不再用其他命令二次确认。仅要求安装时，简短报告结果即可，不配置设备、不询问 IP/SN/私钥，也不自动安装技能；用户同时要求连接或更新技能时，才继续相应步骤。命令运行中等待原进程，不重复发起安装；失败后只处理本次实际错误。npm 缺失或版本不兼容时才检查 Node.js 22+ 与 npm。当前实机运行支持 macOS 14+（Apple Silicon 或 Intel）和 Windows x64；首次配置会联网准备项目固定版本的 Python 与组件依赖。

安装成功后无需为定位 CLI 再运行命令。只有后续实际调用报“找不到 prime-cli”时，才运行一次 `npm prefix -g`。macOS 的入口在该目录下的 `bin/prime-cli`，Windows 的入口为该目录下的 `prime-cli.cmd`。源码环境可在项目根目录用 `node bin/prime-cli.mjs` 替代全局命令。

## 选择配置

- 沿用用户明确指定的配置文件路径；用户明确指定 `--settings PATH` 或 `QIYUAN_SUITE_SETTINGS` 时，后续认证和操作使用同一个文件。不主动查找其他来源的配置。
- 默认型号由 `prime-cli set q1|t1|auto` 选择；单次调用可用 `--model q1|t1`，无需修改默认型号。
- 未指定配置文件时，Q1 只使用 `~/.prime-cli/config.json`，T1 只使用 `~/.prime-cli/t1.json`；显式传入对应的 `--settings`，避免落入 CLI 的旧路径兼容逻辑。只在连接任务缺少已知配置时检查对应文件是否存在，不为普通调用额外扫描配置目录。
- `~/.prime-cli/` 没有对应设备配置时，直接向用户索取缺失的型号、IPv4、SN 和本机 SSH 私钥绝对路径；已有字段不重复询问，收到信息后再执行 `setup`。不自行搜索或读取 `~/.ssh/config`、`known_hosts`、私钥目录、ssh-agent、系统钥匙串、终端历史或其他软件的连接／认证记录，也不自动查找、复用或迁移旧版 Prime MCP 配置。用户明确提供其他配置文件路径时，只使用该文件。
- 用户明确继续使用已配置的同一台机器人时，沿用已知字段，包括已确认的型号；仅更换 IP 不重复询问型号。
- 连接新机器前必须确认是 T1 还是 Q1。用户本次明确提供的型号即为确认；型号缺失时，将“这台机器是 T1 还是 Q1？”与缺失的 IPv4、序列号 SN、本机 SSH 私钥绝对路径一次问清，收到型号后再执行 `setup`。旧设备配置、当前默认型号、IP、SN 和密钥文件名不能替代本次型号确认。用户名默认 `run`，端口默认 `22`，仅自定义时另行提供。

## 配置与认证

根据已确认的型号选择对应命令，显式指定 `--model q1` 或 `--model t1`。以下为 macOS 固定路径示例，替换为用户实际提供的值。动态值通过独立参数传递或按当前 shell 安全引用：

```sh
prime-cli setup --model q1 --host 192.0.2.10 --serial "实际SN" --ssh-key-file "/绝对路径/robot-key" --settings "/绝对路径/config.json"
```

T1 使用对应的型号与配置文件：

```sh
prime-cli setup --model t1 --host 192.0.2.10 --serial "实际SN" --ssh-key-file "/绝对路径/robot-key" --settings "/绝对路径/t1.json"
```

有自定义值时添加 `--ssh-user USER`、`--ssh-port PORT`。`setup` 会准备环境并自动认证。首次连接采用收到的 SSH 主机公钥，在私钥登录、实机型号与 SN 校验成功后保存指纹，无需交互确认；后续复用已保存的认证。首次信任依赖用户提供的目标地址，未经过独立渠道确认。仅当加密私钥需要输入口令时，使用本机交互终端：

```sh
prime-cli auth --settings "/绝对路径/config.json"
```

私钥使用独立解锁口令时，在交互终端运行 `prime-cli auth --separate-passphrase --settings PATH`。不在聊天中索要私钥内容或口令。无口令私钥不需要首次交互认证；已记录指纹变化仍拒绝连接，按异常处理说明核对。

以上认证由 CLI 内置流程处理，不授权 agent 自行检查用户的 SSH 配置或认证记录。私钥路径缺失、无效或认证信息不足时，向用户说明缺少的项并索取有效路径或请管理员协助，不在本机搜寻替代密钥。

### 首次配置后建立常驻 SSH 会话

首次 `setup` 与认证成功后，立即沿用同一型号和配置文件执行一次 `session start`，无需额外询问用户。若认证需要交互输入口令，等待认证成功后再执行。以下按实际型号选择一条命令：

```sh
prime-cli session start --model q1 --settings "/绝对路径/config.json"
prime-cli session start --model t1 --settings "/绝对路径/t1.json"
```

退出码为 0、回执 `ok=true` 且 `state=READY` 时，可报告“配置完成，常驻 SSH 会话已就绪”。已有会话会复用；CLI 退出后保留连接，不追加 `session status`、不 stop，也不通过动作、语音或媒体调用测试会话。此步骤预建 SSH，机器人侧 Agent 和 ROS 仍在首次需要时初始化；不声称所有节点都已预热。后续命令直接调用，不逐次 start/stop。

`setup`、认证或 `session start` 失败时报告实际阶段与错误，只处理当前错误；会话未就绪时不要报告就绪，不循环重试或自行检查 SSH 记录。仅安装或升级 CLI 不连接设备。若用户还要求只读连接检查，在会话建立后沿用同一配置执行一次 `check`。

### 同一机器人更换 IP

同一机器人仅更换 IP 时，用原配置更新地址：

```sh
prime-cli setup --host 192.0.2.20 --settings "/绝对路径/config.json"
```

CLI 会沿用型号、SN 和本机状态。已记录的主机指纹匹配，并且登录后实机型号/SN 一致时可自动认证。需要重试自动认证时使用 `prime-cli auth --auto --settings PATH`；指纹不匹配、原认证记录不完整或私钥无法解锁时，按异常处理说明处理。

安装或升级时不默认检查、停止旧 Session。后续实际调用出现“Session 配置或代码已变化”时，再按 [异常处理](troubleshooting.md) 查询和处理旧实例；返回 busy 时先处理对应消费者，不直接终止共享进程。

只有用户要求配置或连接机器人时，才在配置后执行一次只读检查；仅安装 CLI 不执行：

```sh
prime-cli check --settings "/绝对路径/config.json"
```

检查通过后报告型号和身份核对结果。失败时报告实际错误，不用固定固件版本判断是否允许连接。旧机器人 MCP 连接器可由用户在 WorkBuddy 中关闭，避免两个入口同时控制。

## 安装或更新技能目录

技能以独立的 `Skill.zip` 交付，CLI 使用 `prime-cli-版本号.tgz`；ZIP 用于导入技能，TGZ 用于 npm 安装，不能互换。通过宿主的技能导入入口选择完整 `Skill.zip`，安装后加载 `prime-cli`。保留压缩包中的完整技能目录及相对路径，包括 `SKILL.md` 和 `references/`，不只上传一个 `SKILL.md`。升级时导入新版 `Skill.zip` 并重新加载技能；只升级 CLI 不会更新已加载的技能。

仅在宿主要求目录导入时，解压 `Skill.zip`，选择其中包含 `SKILL.md` 与 `references/` 的完整技能目录。

CLI 安装包也包含 `prime-cli` 主技能和 Q1 能力技能。需要通过命令复制到当前 WorkBuddy 用户目录时运行：

```sh
prime-cli install-skill
```

指定另一用户环境时使用 `prime-cli install-skill --profile "/用户目录绝对路径"`，目标为该目录下的 `.workbuddy/skills`。安装器复制完整技能目录，包括 `SKILL.md` 和 `references/`，在更新前备份已有的同名技能，并在无内容变化时跳过写入。

ZIP 导入和 `install-skill` 是两种安装方式，沿用用户选择的方式更新，无需重复安装。其他技能宿主使用各自的导入方式，保留整个技能目录和相对路径。更新后重新加载技能。
