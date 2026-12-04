# 开发者文档

面向维护 Prime CLI 的开发者，以及利用 Prime CLI 构建机器人 skill 的开发者。以下说明以 2.1.17 当前实现为准。

Release 提供独立的 `prime-cli-developer-docs-版本号.zip`，可直接交给 coding agent。阅读[开发文档包与任务模板](coding-agent.md)，了解包内容、阅读顺序与需求写法。

## 第一部分：维护 / 开发项目

阅读[维护 / 开发项目](maintenance.md)，了解当前架构和目录职责、本地环境、运行与测试配置，以及分支、提交、合并和发布流程。

## 第二部分：基于 Prime CLI 开发 skill

可从 Release 导入 `prime-cli-skill-developer-版本号.zip`，使用交互式开发技能。它携带本部分文档、两条路线的模板和该 Release 的最新 CLI 包；先询问用途，解释并确认依赖方式，再创建业务 skill。强依赖会初始化 Node.js 项目并安装配套包。

阅读[skill 开发指南](skills/README.md)，先判断依赖方式，再选对应路线：

| 路线 | skill 的实现 | 阅读 |
| --- | --- | --- |
| 弱依赖 | `SKILL.md` 告诉 WorkBuddy 等 agent 何时、如何调用已安装的 `prime-cli` | [命令能力与 skill 示例](skills/weak-dependency.md) |
| 强依赖 | 自己的 Node.js 业务代码导入 `prime-cli`，通过上层函数构建流程，skill 调用该业务入口 | [Node 模块接口与代码示例](skills/strong-dependency.md) |

![skill 依赖选择与调用链](../images/skill-dependency.svg)

弱 / 强依赖取决于实现方式。同样是机器人导览，agent 逐条执行现成命令属于弱依赖；业务程序持有客户端、保存进度并控制多设备属于强依赖。

安装环境交给[用户安装文档](../user/installation.md)，全部机器人能力见[工具清单](../工具清单.md)。
