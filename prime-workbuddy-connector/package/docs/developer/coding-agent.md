# 将开发文档交给 coding agent

[开发者总览](README.md) · [维护 / 开发项目](maintenance.md) · [skill 开发](skills/README.md)

从 [GitLab Releases](https://code.iqiyuan-robot.com/luyukai/prime-cli/-/releases) 下载 `prime-cli-developer-docs-版本号.zip`，解压后将整个目录放入 coding agent 的工作区；支持 ZIP 附件的 agent 也可直接读取压缩包。让 agent 从包根的 `START_HERE.md` 开始阅读，再提供你的具体需求。

文档包保留原目录和相对链接，包含开发与安装指南、完整工具清单、架构配图、公开类型 `index.d.mts`、现有 skill 与 references，以及已标注的历史设计 / 验证资料。安装与业务开发使用同一 Release 的 `.tgz`；修改 Prime CLI 本身时，另提供同版本标签对应的源码。

## 阅读顺序

1. [开发者总览](README.md)：确认是维护 Prime CLI，还是开发调用它的业务 / skill。
2. 维护项目读[维护指南](maintenance.md)；业务 / skill 开发读[依赖方式选择](skills/README.md)，再选[弱依赖](skills/weak-dependency.md)或[强依赖](skills/strong-dependency.md)。
3. 查阅[完整工具清单](../工具清单.md)、[公开类型](../../index.d.mts)和[主技能示例](../../skills/prime-cli/SKILL.md)。
4. 涉及安装、认证或运行配置时读[用户安装文档](../user/installation.md)。
5. 需要设计背景时再读[专题资料索引](../README.md)。历史文档和未实现设计需与当前指南、源码和工具 schema 核对。

## 可直接交给 agent 的任务模板

```text
请基于我提供的 Prime CLI 开发文档包完成以下开发任务。

需求：<目标、输入、期望输出、完成标准>
开发类型：<维护 Prime CLI / 开发业务程序 / 开发 skill>
目标机器人：<Q1 / T1 / 两者>
运行环境：<macOS / Windows；Node.js 版本；agent 宿主>
依赖方式：<CLI 弱依赖 / Node.js 模块强依赖 / 请根据需求选择>
项目目录与依赖：<源码目录；同版本 .tgz 路径或已安装版本>
验证条件：<离线测试；是否有已配置且获准操作的测试设备>

先读取 START_HERE.md 和 docs/developer/coding-agent.md，按阅读顺序
确认架构、公开接口与现有示例，再实现需求并运行相关验证。
工具参数以目标型号的 list / describe 或 describeTool 返回的 schema 为准；
这些元数据查询可离线执行。使用公开 CLI 或 createClient / ToolError 接口，
不要假定历史设计中尚未实现的 API 已可调用。
动态命令参数通过 JSON 序列化和 --args-file 传入。
结果未知时保存 request_id 并查询，不自动重发机器人操作。
交付代码、运行方式、测试结果及仍需实机验证的部分。
```

只需提供开发所需的型号、配置路径和环境信息；私钥、口令及会话 token 留在本机，按安装文档在本机交互认证。
