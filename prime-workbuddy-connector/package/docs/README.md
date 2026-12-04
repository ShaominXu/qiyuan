# 项目文档

本目录按用户与开发者组织。当前使用说明以以下入口为准，接口清单根据 2.1.17 源码核对（2026-11-14）。

## 用户安装文档

[安装与连接 Q1 / T1](user/installation.md)：安装包与技能导入、macOS / Windows 配置、SSH 认证、常驻会话、首次使用、升级与常见错误。

## 开发者文档

开发者文档分为两部分，见[开发者总览](developer/README.md)：

1. [维护 / 开发项目](developer/maintenance.md)：当前架构、目录职责、开发环境、运行配置、测试、分支 / 提交 / 合并规范与发布。
2. [基于 Prime CLI 开发 skill](developer/skills/README.md)：[弱依赖：教 agent 使用 CLI](developer/skills/weak-dependency.md)与[强依赖：以 Node 模块构建业务](developer/skills/strong-dependency.md)。

[完整工具清单](工具清单.md)同时覆盖 Q1 / T1，列出的每项工具也对应 Node 客户端的同名函数。

## 专题设计与验证记录

这些文件保留设计背景、当时环境和验证范围；设计文档中的拟议接口不能视为已开放 API。

| 文档 | 定位 |
| --- | --- |
| [长期会话设计](persistent-session-design.md) | 当前实现状态、目标方案和待办；后半部分含未实现设计 |
| [会话 Q1 实机验证](session-hardware-validation-2026-11-13.md) | 2026-11-13 的 SSH、ROS 订阅和视频共享验证 |
| [工具预检审计](tool-preflight-audit-2026-11-13.md) | 工具预检行为专项审计 |
| [T1 屏幕诊断](t1-screen-diagnostics-2026-11-13.md) | 原厂屏幕运行时诊断 |
| [T1 音频回传](audio-capture.md) | 五项回传工具、运行中增益、OBS 接入及验证边界 |
| [讲话动作调研](SDK说话伴随动作调研.md) | 语音与原厂动作资源调研 |
| [固件兼容说明](固件兼容说明.md) | 取消固件版本白名单的背景 |

## 兼容入口与历史资料

旧链接保留，方便既有使用者找到新入口。[WorkBuddy 新手指南 Markdown](WorkBuddy%20连接启元%20Q1%20和%20T1%20新手指南.md)已指向用户安装文档。其同名 HTML 仍是现有发布脚本生成 PDF 的输入，发布时需同步核对；新 Markdown 文档并不会自动转换成该 HTML。

[Prime MCP 中文使用指南](Prime%20MCP%20中文使用指南.md)、[链路与配置](链路与配置.md)、[验证记录](验证记录.md)和[工具精简说明](工具精简说明.md)属于历史资料，不作为当前 CLI 安装或 API 规范。

## 图示源文件

架构图与流程图以可编辑的 SVG 保存于 [images/](images/)，Markdown 使用相对路径引用：

- [当前项目架构](images/project-architecture.svg)
- [用户安装流程](images/installation-flow.svg)
- [skill 依赖选择与调用链](images/skill-dependency.svg)
- [开发、合并与发布流程](images/contribution-flow.svg)

旧 [cli-architecture.svg](cli-architecture.svg) 和 [cli-session-architecture.svg](cli-session-architecture.svg)继续服务于历史设计文档；当前架构以本目录新图为准。
