# Prime CLI

`prime-cli` 是启元 Q1 / T1 机器人的命令行工具，也可作为 Node.js 模块使用。WorkBuddy 等 agent 通过本机终端调用 CLI，Node.js 应用通过函数 API 调用同一套工具。当前版本 **2.1.17**，注册 **Q1 36 项、T1 49 项**工具（不重复计算兼容别名）。

T1 新增五项扬声器音频回传工具，可将带令牌的本机 WAV 流交给 OBS，支持运行中增益调整及电平诊断；回传不保证只含 TTS，实机效果仍需验收。见 [音频回传说明](docs/audio-capture.md)。

![Prime CLI 当前架构](docs/images/project-architecture.svg)

## 按角色阅读

| 读者 | 文档入口 | 内容 |
| --- | --- | --- |
| 用户 / 设备操作员 | [用户安装文档](docs/user/installation.md) | 获取安装包、安装 CLI 和 skill、配置 Q1/T1、认证、连接、升级和排障 |
| 项目维护者 | [维护 / 开发项目](docs/developer/maintenance.md) | 当前架构、本地开发与运行、测试、分支提交合并规范、发布 |
| skill 开发者 | [基于 Prime CLI 开发 skill](docs/developer/skills/README.md) | 弱依赖与强依赖的选择、场景示例、命令能力和 Node.js 上层接口 |

[开发者文档总览](docs/developer/README.md) · [完整工具清单](docs/工具清单.md) · [全部文档与历史资料](docs/README.md)

Release 同时提供 `prime-cli-developer-docs-版本号.zip` 开发文档包。解压后可将整个目录交给 coding agent，从 `START_HERE.md` 开始阅读并按[任务模板](docs/developer/coding-agent.md)提供开发需求。

需要交互式创建业务 skill 时，导入 Release 的 `prime-cli-skill-developer-版本号.zip`。它会先了解用途，让开发者确认强 / 弱依赖，再按模板创建 skill；强依赖同时初始化 Node 项目并安装随包提供的 Prime CLI。详见 [skill 开发指南](docs/developer/skills/README.md)。

## 快速开始

需要 Node.js 22+ 和 npm；实机运行支持 macOS 14+（Apple Silicon / Intel）与 Windows x64。从项目 [GitLab Releases](https://code.iqiyuan-robot.com/luyukai/prime-cli/-/releases) 下载可信的 `.tgz`，按实际文件名安装：

```sh
npm install -g --ignore-scripts ./prime-cli-2.1.17.tgz
prime-cli setup --model q1
prime-cli session start --model q1
prime-cli check --model q1
```

首次配置需机器人 IPv4、SN 和本机 SSH 私钥路径；T1 将 `q1` 替换为 `t1`。首次 `setup` 联网准备固定版本的 Python 与组件依赖，并自动认证；加密私钥的口令在本机交互终端输入。详细步骤和 Windows 示例见[用户安装文档](docs/user/installation.md)。

```sh
prime-cli list --model q1
prime-cli describe qiyuan_speak_text --model q1
prime-cli qiyuan_speak_text --model q1 --args '{"text":"你好","gestures":false}'
```

工具调用返回 JSON 回执；受理与实体完成需按具体回执区分。实际操作复用常驻 SSH；未知结果不自动重发。CLI 和 skill 分别安装、分别更新，无需注册 MCP 服务。
