---
name: prime-cli-skill-developer
description: 与开发者交互，明确机器人 skill 的用途，建议并确认 Prime CLI 的强依赖或弱依赖路线，再按模板创建 skill；强依赖路线同时初始化 Node.js 项目并安装配套最新 Prime CLI 包。用于基于 Prime CLI 开发业务 skill。
---

# 基于 Prime CLI 开发 skill

帮助开发者创建自己的机器人业务 skill。文件路径相对于本技能目录；Release 技能 ZIP 包含开发文档快照、两条路线的模板和该 Release 最新的 Prime CLI `.tgz`。

## 1. 先了解用途

先向开发者询问：“你希望这个 skill 做什么？用户在什么场景下触发它，完成后应得到什么结果？”用户已经说明用途时，概括已知需求，只追问影响实现的缺失信息，例如是否保存进度、持续运行、调用其他服务或协调多台机器人。此时先交流需求，不创建文件或安装依赖。

## 2. 建议路线，让开发者确认

阅读 [skill 开发总览](references/prime-cli/docs/developer/skills/README.md)，按实现判断：

- **弱依赖**：agent 按 skill 说明直接调用已安装的 `prime-cli`，由现成工具和 batch 完成操作。简单命令、问答、预览及 agent 临时编排通常适用。
- **强依赖**：自己的 Node.js 业务代码导入 `prime-cli`，管理持久状态、确定性流程、客户端生命周期或多设备协作，再由 skill 调用业务入口。

不能仅凭“问答”“导览”等场景名称决定路线。用开发者的实际需求解释建议，说明另一条路线的取舍，然后明确询问：“建议采用【弱 / 强依赖】，原因是……。你确定采用这条路线吗，还是选择另一条？”**收到开发者明确确认后，才进入创建与安装。**用户主动明确选择路线可作为确认；含糊回答、无回复或等待超时不能替代确认。开发者改变业务执行方式时重新确认受影响的路线。

## 3. 确认后按模板创建

一次收集仍缺少的 skill 名称、输出目录、Q1 / T1 型号、宿主与验收标准。沿用已有信息；名称使用小写字母、数字和连字符。新目录需完整保存 SKILL.md、references 与业务资源；已有项目先查看相关文件，保留开发者的已有实现。

读取 [发布包信息](references/release.json)，其中 `packageFile` 相对于本技能根目录。它指向同一 Release 携带的最新 `.tgz`，版本由发布流水线从 package.json 与 npm pack 核对。不要使用公共 npm 的 `prime-cli@latest`：该项目通过私有 GitLab Release 交付。用户要求比此技能更新的版本时，从 [GitLab Releases](https://code.iqiyuan-robot.com/luyukai/prime-cli/-/releases) 获取最新非预发布开发技能 ZIP，使用其文档与包；无法访问时说明无法确认更新版本，不把旧快照称为当前最新。

### 弱依赖路线

1. 阅读 [弱依赖开发指南](references/prime-cli/docs/developer/skills/weak-dependency.md)。复制 [弱依赖 SKILL.md 模板](assets/templates/weak/SKILL.md) 和 [回执说明](assets/templates/common/receipts.md) 到输出目录，按已确认需求替换模板变量。
2. 写清触发条件、输入、型号 / 配置选择、实际命令、回执解释与完成标准。动态参数以 JSON 序列化写入文件，通过 `--args-file` 传入。业务步骤需实际可执行，不留下模板变量。
3. 不为弱依赖创建 Node 业务项目。CLI 未安装且开发所需时，使用本技能 `packageFile` 指向的 `.tgz` 执行一次 `npm install -g --ignore-scripts --no-audit --no-fund PACKAGE_PATH`；不因创建 skill 自动连接机器人。

### 强依赖路线

1. 阅读 [强依赖开发指南](references/prime-cli/docs/developer/skills/strong-dependency.md)。复制 [强依赖 SKILL.md 模板](assets/templates/strong/SKILL.md)、[回执说明](assets/templates/common/receipts.md) 和 `assets/templates/strong/app/` 到输出目录；将 `assets/templates/strong/request.example.json` 放入输出 skill 的 `references/`，按需求实现业务流程并替换示例字段。
2. 在输出 skill 的 `app/` 中执行 `npm init -y`，设置 `private: true`、`type: "module"`、Node.js `>=22`，并为 `run.mjs` 设置脚本入口。已有 Node 项目按现有结构接入，保留原 package.json 与 lockfile 的相关设置。
3. 将本技能携带的 `.tgz` 复制到业务项目的 `app/vendor/`，再在 `app/` 中执行 `npm install --ignore-scripts --no-audit --no-fund ./vendor/实际包名.tgz`，生成 package-lock.json。保留 vendor 包和 lockfile，使项目移动后仍能安装；不将 node_modules 打入交付 ZIP。
4. 业务实现从包根导入 `createClient`、`ToolError`。`run.mjs` 模板提供 JSON 请求入口与离线 `--describe`，`workflow.mjs` 中的讲话只是可替换的起点；按确认用途完成真实逻辑、必要的进度持久化与恢复。skill 的执行说明调用这个入口，而非把强依赖写成逐条 CLI 指令。
5. 使用 [工具清单](references/prime-cli/docs/工具清单.md)、[公开类型](references/prime-cli/index.d.mts) 和目标型号的 `describeTool` 核对接口。返回值是工具 result，失败通过 ToolError 处理；关闭自己的客户端，按业务所有权处理后台任务。

文档快照缺失、发布信息缺失或包不存在时，不执行猜测的安装命令。源码 checkout 中资源由 `npm run build:skill-developer` 生成，完整可导入技能以 `dist/prime-cli-skill-developer-版本号.zip` 为准。

## 4. 验证与交付

核对生成 skill 的 frontmatter、名称、相对链接与模板变量替换。按需求运行离线验证；强依赖至少验证模块导入与 `node app/run.mjs --describe 工具名 型号`，这不连接设备。只有开发者已提供配置且授权实机操作时才执行硬件验证。

交付完整 skill 路径、已确认的依赖方式、实际安装的包版本、运行 / 导入方法、验证结果与仍需实机确认的部分。动态业务数据不要拼接进 shell；回执未知时保留 request_id 并查询，不自动重发。设备安装与认证按 [用户安装文档](references/prime-cli/docs/user/installation.md) 在本机处理。
