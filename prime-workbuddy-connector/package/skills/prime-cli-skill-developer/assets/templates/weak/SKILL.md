---
name: "{{skill_name}}"
description: "{{description}}"
---

# {{title}}

{{goal}}

## 输入与目标

目标型号：{{model}}。沿用用户明确提供的配置文件与本次任务参数，缺少必需输入时一次问清。宿主需具备本机终端与文件访问能力，并已安装 Prime CLI。

## 执行步骤

{{workflow}}

动态参数使用 JSON 序列化写入 UTF-8 文件，通过 `prime-cli 工具名 --model 型号 --settings 配置路径 --args-file 请求文件` 调用。已知参数直接执行；参数未知时才查询相应 `describe`。

## 回执与完成标准

按 [回执规则](references/receipts.md) 检查退出码、外层 ok 和各项 result。{{acceptance}}
