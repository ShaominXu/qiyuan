# 基于 Prime CLI 开发 skill

[开发者总览](../README.md) · [维护 / 开发项目](../maintenance.md) · [完整工具清单](../../工具清单.md)

本指南中的 skill 是供 WorkBuddy 等 agent 加载的任务说明与资源。依赖方式由执行链决定：**agent 直接调用 CLI 是弱依赖；自己的代码导入 Prime CLI 函数并构建业务是强依赖**。

## 使用交互式开发技能

从 [GitLab Releases](https://code.iqiyuan-robot.com/luyukai/prime-cli/-/releases) 下载 `prime-cli-skill-developer-版本号.zip`，通过宿主的技能导入入口导入完整 `prime-cli-skill-developer/` 目录。不要只上传 SKILL.md；开发文档、模板与 `.tgz` 都需要保留。

告诉 agent：“使用 prime-cli-skill-developer 帮我创建一个机器人 skill。”它会先询问用途和完成效果，根据业务实现建议强 / 弱依赖，让你确认后再按模板创建。强依赖路线还会初始化 Node.js 项目，将随包的 CLI `.tgz` 保存到项目 vendor 中并安装，生成 lockfile。

技能包的“最新包”是同一 Release 构建时生成的版本，文档与包同步。需要更新版本时导入最新 Release 的开发技能 ZIP；只升级全局 CLI 不更新已导入的开发技能。创建业务 skill 不会自动连接机器人。

包内结构：

```text
prime-cli-skill-developer/
├── SKILL.md
├── references/
│   ├── release.json
│   └── prime-cli/              # 原目录结构的开发指南、工具清单与公开类型
└── assets/
    ├── templates/              # 弱 / 强依赖 SKILL.md 与 Node 业务入口模板
    └── packages/
        └── prime-cli-版本号.tgz
```

![依赖选择与调用链](../../images/skill-dependency.svg)

## 1. 弱依赖：把 Prime CLI 当作工具

skill 主要定义触发场景、参数选择、调用顺序与回执解读。机器人的底层执行由已安装的 `prime-cli` 完成，skill 无需导入源码。宿主需具备本机终端和文件访问能力。

阅读[弱依赖开发指南](weak-dependency.md)：当前 CLI 能力、完整 skill 模板、JSON 传参、batch、回执与会话规则。

## 2. 强依赖：以 Node 模块构建业务

自己的项目将 Prime CLI 安装为 Node.js 依赖，基于源码封装的上层函数实现持久状态、业务判断、事件处理或多设备协作，再让 skill 调用项目脚本或服务。建议从包根导入公共 API，固定版本并提交 lockfile。

阅读[强依赖开发指南](strong-dependency.md)：安装方法、完整上层接口表、同名工具函数、错误与取消语义、可运行的业务脚本。

## 3. 哪些场景属于哪一类

| skill 场景与实现 | 依赖方式 | 原因 |
| --- | --- | --- |
| “让机器人介绍自己”：agent 调用 `qiyuan_speak_text` | 弱 | 直接映射单个现成命令 |
| 展厅欢迎：agent 用 batch 挥手后讲话，并按回执回复用户 | 弱 | 顺序和冲突处理由 CLI 已有 batch 完成 |
| 语音问答：agent 调用 `qiyuan_ask_question`，收到答案后生成回应 | 弱 | 问题、回答和 quick_reply 已有 CLI 能力 |
| 摄像头巡检：agent 打开预览、截图并读取状态 | 弱 | 按需使用现成媒体命令 |
| 闯关教学：Node 程序保存题号、成绩和恢复点，循环调用问答 API | 强 | 业务代码需要结构化结果和持久状态 |
| 多机器人导览：Node 程序持有 Q1 / T1 客户端，分派任务并汇总回执 | 强 | 需要进程内设备隔离、生命周期和业务调度 |
| 企业设备面板：自己的服务导入 API，将状态 / 错误映射到界面与日志 | 强 | 产品执行依赖模块函数，需固定依赖版本 |
| 确定性动作流程：Node 状态机根据上一个回执决定下一步并保存进度 | 强 | 流程逻辑由自己的代码负责，而非 agent 临时编排 |

场景名称不是固定分类。例如题目很少、由 agent 逐题调用 CLI 的问答 skill 仍是弱依赖；复杂 skill 若只生成命令、没有导入模块，也不属于这里的强依赖。强依赖可以组合已开放功能；需要尚未开放的底层能力时，先按[维护指南](../maintenance.md)扩展工具与公共类型，再使用新版本。
