---
name: "{{skill_name}}"
description: "{{description}}"
---

# {{title}}

{{goal}}

## 输入与目标

目标型号：{{model}}。沿用用户明确提供的配置文件与本次业务输入，缺少必需信息时一次问清。业务项目位于本技能的 `app/`，需要 Node.js 22+；首次使用在 app 中执行 `npm ci --ignore-scripts --no-audit --no-fund`。

## 执行步骤

{{workflow}}

将业务输入以 JSON 序列化写入 UTF-8 请求文件，字段包含 model、settings 与 input。从本技能目录运行 `node app/run.mjs --run 请求文件`；从其他工作目录调用时将 app/run.mjs 与请求文件解析为绝对路径。

业务流程、状态与 Prime CLI 客户端由 app 管理。请求示例见 [JSON 输入](references/request.example.json)，回执约定见 [回执规则](references/receipts.md)。{{acceptance}}
