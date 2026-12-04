# 维护 / 开发 Prime CLI

[开发者总览](README.md) · [skill 开发](skills/README.md) · [用户安装](../user/installation.md)

基线：2.1.17，2026-11-14。本文区分源码已实现的行为与团队协作建议；GitLab 的审批人数、保护分支设置需按项目实际配置执行。

## 1. 当前架构

![当前项目架构](../images/project-architecture.svg)

Prime CLI 是 ESM Node.js 项目，没有编译步骤，也无需启动 MCP 服务。两种入口共享工具注册、Zod 严格参数校验、默认值和执行逻辑：

- **CLI 入口**：`bin/prime-cli.mjs` 解析参数、选择型号与配置，调用 handler，向 stdout 输出 JSON 回执并设置退出码。
- **Node 模块入口**：`index.mjs` 导出 `createClient`、`ToolError`，`index.d.mts` 提供类型；每个客户端通过独立 Node Worker 隔离设备环境，返回 Promise 结果。

工具由 `src/tools.mjs` 按 Q1 / T1 延迟加载；`src/cli/tool-names.mjs` 将共用名称和 Q1 兼容别名归一化，再注册 `qiyuan_batch`。Q1 目前 36 项、T1 49 项，别名不增加注册项数。

实机通信以 SSH 为底层：本机 Python Session Service 持有 Paramiko transport，Node / Python client 自动发现和复用服务。具名请求写入 SQLite 操作账本；本地调用使用 token 认证。ROS 能力按需部署和启动机器人侧 Agent，复用 context、client 与订阅。状态 RPC、原生动作和媒体根据能力走相应适配器。

视频、音频、问候与虚拟摄像头仍由本机 Python 组件管理。视频 Broker 按设备身份共享一个 RTSP reader，向多个本机消费者分发帧。T1 的有界 MQTT 速度流仍由单次 Node 调用管理，借用共享 SSH 隧道；不是所有处理都已移入 Session Service。

| 目录 / 文件 | 职责与典型修改 |
| --- | --- |
| `bin/prime-cli.mjs` | CLI 子命令、输入输出、信号与退出码 |
| `index.mjs`、`index.d.mts`、`src/api/` | 公共函数入口、类型、Worker 与错误对象 |
| `src/cli/` | 配置发现、型号、交互 setup、名称与别名 |
| `src/tools.mjs`、`src/q1/registry.mjs` | 统一注册、Zod schema、工具元数据 |
| `src/q1/` | Q1 RPC、原生控制、语音、媒体、batch、SSH 适配 |
| `src/t1/control/` | T1 状态、变形、姿态、移动、动作、舵机、任务管理 |
| `src/session/`、`components/session_*.py` | Session 发现、SSH 所有权、账本、Agent 与通道租约 |
| `setup.mjs`、`authenticate.mjs`、`src/install/` | 配置、认证、固定 Python 准备、技能复制 |
| `components/` | SSH / 原生 / ROS 适配与本机音视频、屏幕、问候组件 |
| `skills/` | agent 主技能、能力技能和按需读取的 references |
| `tests/` | Node / Python 离线回归与模拟服务 |
| `runtime-policy.json`、`bootstrap/uv/`、`requirements/` | uv 校验、Python 版本、分平台依赖锁与测试依赖 |
| `scripts/`、`.gitlab-ci.yml` | 打包、连接器 ZIP / PDF、更新日志与 GitLab Release |
| `docs/` | 当前 Markdown 文档、SVG 图和历史设计 / 验证记录 |

### 生命周期与实现边界

`list` / `describe` 离线可用；实际调用才要求配置与认证。CLI 退出或 `client.close()` 不关闭共享 Session 或持续媒体任务。默认闲置 1800 秒回收，配置字段 `session_idle_seconds` 可调整；在途操作、媒体通道和转发阻止回收。`session stop` 有活跃任务时返回 busy。

Session 指纹包含配置及相关代码；修改后旧实例可能拒绝新请求。确认无在途任务后用同一配置 `session stop`，再重新调用。结果未知时保留 `request_id` 查询，不重发业务请求，不自动切换 legacy transport。

实现状态见[会话设计](../persistent-session-design.md)开头和[Q1 实机验证](../session-hardware-validation-2026-11-13.md)。设计文档后续章节中的 UUIDv7、warmup、取消 API 等尚未实现；当前请求 ID 是 UUIDv4。Q1 首轮验证不代表 T1、断网恢复或长期运行已完成实机验收。

## 2. 本地开发环境

| 环境 | 要求 |
| --- | --- |
| Node.js / npm | Node.js 22+；使用 `npm ci` 按 `package-lock.json` 安装 |
| Python 测试 | Python 3.12，独立虚拟环境，依赖见 `requirements/test.txt` |
| 实机运行 | macOS 14+ arm64 / x64，或 Windows x64；可访问机器人 SSH |
| 实机 Python | setup 使用随包 uv 0.13.6，准备 CPython 3.12.14 和对应平台固定依赖 |
| Linux | GitLab 离线测试与发布可在 Linux 运行；当前实机 setup 不支持 Linux |

```sh
git clone https://code.iqiyuan-robot.com/luyukai/prime-cli.git
cd prime-cli
npm ci --ignore-scripts
node bin/prime-cli.mjs --help
node bin/prime-cli.mjs list --model q1
node bin/prime-cli.mjs describe qiyuan_transform --model t1
```

源码直接运行，无需全局安装；`npm start -- list --model t1` 等价于调用本地入口。`npm run build` 实际执行 `npm pack`，生成安装包。

Python 测试环境（macOS / Linux）：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements/test.txt
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

Windows PowerShell 将上述解释器换为 `py -3.12`，虚拟环境解释器换为 `.venv\Scripts\python.exe`，无需激活脚本。`.venv/` 应保留在本机，不提交。

测试环境与 setup 管理的实机环境分别维护，不手工将测试解释器写入设备配置。运行时依赖来自 `requirements/macos-arm64.txt`、`macos-x64.txt` 或 `windows-x64.txt`，PyPI 源为 `https://pypi.tuna.tsinghua.edu.cn/simple`；解释器通过 uv 官方渠道下载。单次探测 / HTTP 请求预算 120 秒，单个下载步骤总预算 10 分钟。

## 3. 本地运行与配置

准备目标型号、IPv4、SN、本机私钥绝对路径。建议为开发测试设备显式指定配置，后续所有命令使用同一文件，避免默认型号切换影响目标。以下为 macOS 示例，地址是文档占位值：

```sh
node bin/prime-cli.mjs setup --model q1 --host 192.0.2.10 --serial "实际SN" --ssh-key-file "/绝对路径/robot-key" --settings "$HOME/.prime-cli/dev-q1.json"
node bin/prime-cli.mjs session start --model q1 --settings "$HOME/.prime-cli/dev-q1.json"
node bin/prime-cli.mjs check --model q1 --settings "$HOME/.prime-cli/dev-q1.json"
```

`setup` 写配置、准备 Python 并自动认证。若加密私钥需要口令，在本机交互终端运行 `node bin/prime-cli.mjs auth --model q1 --settings PATH`；独立解锁口令加 `--separate-passphrase`。用户名默认 `run`，SSH 端口默认 22，可通过 `--ssh-user`、`--ssh-port` 修改。

| 配置 / 状态 | 当前位置与行为 |
| --- | --- |
| 配置选择 | `--settings` / API `settings` 优先，其次 `QIYUAN_SUITE_SETTINGS`；然后按显式型号或已保存的 `model.json` 偏好发现配置 |
| 默认配置 | Q1 通常 `~/.prime-cli/config.json`；T1 `~/.prime-cli/t1.json`；Q1 默认路径被占用时可使用 `q1.json` |
| 旧配置兼容 | 未显式指定时还可能发现 `~/.prime-mcp/config.json`、`~/.config/prime-mcp/suite-settings.json`；新开发流程建议显式指定 |
| 配置身份 | `robot_model` 为 Q1 / T1，兼容旧 `app_id`；显式型号与文件不一致时报错 |
| 设备字段 | `robot_host`、`expected_serial`、SSH 用户 / 端口 / 私钥路径、`state_dir`、`python_path` 等由 setup 管理 |
| Python 运行时 | CLI setup 放在 `~/.prime-cli/runtime/`；解释器与依赖目录不要跨机器或平台复制 |
| 会话发现 / 账本 | `~/.prime-cli/sessions/`，按配置文件路径隔离，含 manifest、token 和 SQLite 等本机状态 |
| 媒体 / 动作状态 | 配置的 `state_dir`；默认位于 `~/.workbuddy/local_storage/` 的对应设备目录 |
| legacy 调试 | `PRIME_SESSION_MODE=legacy` 显式选择旧模式；未知回执不可据此自动重试 |

配置字段由 setup 更新；首次主机公钥在私钥登录与实机型号 / SN 核对成功后保存，已有指纹变化时拒绝连接。机器人凭据、配置和运行状态留在本机。

源码修改后重新启动 CLI 即可加载；Node API 客户端需 `close()` 后重建。若旧 Session 报代码 / 配置变化，先处理活跃任务，再停止旧实例；不要删除账本或 kill 共享服务代替该流程。

## 4. 测试与验证

根据变更运行相关离线测试，代码合并前运行 Node 和 Python 全量回归：

```sh
npm test
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

Node 测试涵盖 CLI、API 隔离与 schema 一致性、batch 冲突、语音、T1 动作 / 变形、运行时和发布辅助逻辑；Python 测试覆盖认证、原生控制、会话 / Agent / 通道、音视频与屏幕等。测试使用模拟设备和服务，不需要生产机器人。Python 会话测试会启动 Node CLI，因此同时需要 Node 与 npm 依赖。

| 变更 | 验证重点 |
| --- | --- |
| 注册项 / 参数 / 公共 API | `tests/cli.test.mjs`、`api.test.mjs`，两型号工具与别名、无配置元数据查询 |
| batch / 语音 / 动作 | 对应 Node / Python 回归，资源冲突、先后顺序、默认动作、未知回执不重发 |
| 会话 / 媒体 | 请求账本、SSH 复用、订阅生命周期、消费者停止隔离 |
| 依赖 / 打包 | runtime 测试、`npm pack --dry-run --json`，确认包内入口、组件、skills、文档与图 |
| 纯文档 | 核对命令 / API、相对链接、SVG 渲染和包内文档；不需要新增镜像实现的单元测试 |

需要 GitLab 格式的本地报告时：

```sh
mkdir -p reports
npm run test:ci
.venv/bin/python -m xmlrunner discover -s tests -p 'test_*.py' -o reports/python
```

报告为 `reports/npm-junit.xml` 与 `reports/python/*.xml`。CI 即使测试失败也上传已有报告，在流水线 Tests 页展示并保留一周；依赖安装失败、测试未启动时没有报告。

实机验证单独记录型号、版本、现场条件、命令和脱敏回执；软件受理不等于实体完成。不要用离线测试结果宣称硬件已验证。

## 5. 分支、提交与合并规范

![开发、合并与发布流程](../images/contribution-flow.svg)

以下为本项目文档约定的协作流程，仓库没有额外提交钩子来强制这些格式。

1. 从最新 `main` 创建 `feature/<主题>`，一个分支聚焦一个任务，不直接在 `main` 开发。修复与文档也可使用该前缀，如 `feature/docs-restructure`。
2. 提交前审阅 diff、运行适合变更的检查，按文件或 patch 暂存，避免混入本机配置、密钥、报告、安装包与其他任务。
3. 使用 `feat:`、`fix:`、`docs:`、`refactor:`、`test:`、`ci:`、`chore:` 等提交类型，标题说明行为；复杂变更在正文说明原因、兼容性与验证。
4. 推送功能分支，向 `main` 创建 GitLab Merge Request。MR 说明问题、结果、影响型号、验证方式和未验证边界；关联文档与 schema / 类型变更，并检查 MR 关联的 test pipeline。
5. 评审通过且 MR 测试流水线通过后合并；更新提交后确认测试覆盖最新提交。建议 squash 整理零碎提交；有必要保留独立提交时使用项目允许的合并方式。合并前同步 `main`，解决冲突后复验受影响部分。

```sh
git switch main
git pull --ff-only origin main
git switch -c feature/your-topic
# 修改后按实际文件暂存
git add docs/developer/maintenance.md
git commit -m "docs: explain local development and merge workflow"
git push -u origin feature/your-topic
```

**合并请求与测试流水线**：`.gitlab-ci.yml` 的 `npm-test` / `python-test` 会在创建目标为 `main` 的 MR，以及向该 MR 的源分支提交新代码时运行；普通功能分支 push 没有关联 MR 时不运行测试。直接 push 或合并到 `main` 后也会运行两套测试。合并前检查 MR 关联流水线的测试 job、报告与提交 SHA，确认最新提交测试通过；本地验证结果可作为补充，不能替代 MR 测试结果。合并后再检查 `main` 流水线通过，再发布标签。标签流水线只打包 / 发布，不运行测试。

**合并门禁**：GitLab 项目 Settings → Merge requests → Merge checks 启用“流水线必须成功”，并保持“跳过的流水线视为成功”关闭。最新流水线失败、仍在运行或没有可用流水线时，MR 不能合并；还需满足 `Maintainer review` 的审批要求。该项目设置由 GitLab 保存，CI 规则需要推送到 MR 的源分支后才能生效。普通 MR 流水线测试源分支代码，合并后的 `main` 流水线测试实际合并结果。

## 6. 打包与发布

`package.json` 为 `private: true`，交付采用 `.tgz` 与 GitLab Generic Package Registry，不能假定 npm 公共仓库可安装。`files` 白名单决定包内容，新文档 / SVG / 组件必须确认被打包。

发布前在功能分支更新版本，自动同步 `package.json` 与 lockfile：

```sh
npm version 2.1.17 --no-git-tag-version --ignore-scripts
git add package.json package-lock.json
git commit -m "chore: bump version to 2.1.17"
```

本次准备发布的版本为 2.1.17。走 MR 合并，确认 `main` 测试通过后，再对已合并提交打同版本标签：

```sh
git switch main
git pull --ff-only origin main
git tag v2.1.17
git push origin v2.1.17
```

标签必须与 `package.json` 版本完全一致。CI 生成 `.tgz`、`prime-workbuddy-connector-版本号.zip`、`prime-cli-developer-docs-版本号.zip` 和 `prime-cli-skill-developer-版本号.zip`，上传 Package Registry 并创建 Release。连接器包含 CLI 包、完整主技能 `skill.zip` 和 WorkBuddy PDF 指南；开发文档包以 `START_HERE.md` 为入口，供 coding agent 阅读，详见[任务模板](coding-agent.md)；交互式开发技能包含开发文档、强 / 弱依赖模板和同版本 `.tgz`，见[skill 开发指南](skills/README.md)。发布下载链接长期保留，CI 临时产物保留一周。私有项目下载需要相应权限，同名 Release 已存在时创建失败。

连接器和交互式开发技能都内嵌 `.tgz`。为避免 CI 产物重复传输大包，`npm-pack` 在构建后直接上传开发技能 ZIP 到 Package Registry；后续 release job 上传连接器、CLI 与开发文档包，再创建包含四个链接的 Release。直接上传使用同样的 CI_JOB_TOKEN 与内部 CA 配置。

开发文档包可单独构建，只需 Node.js 22+ 与 Python 3，无需 Chromium 或机器人配置：

```sh
npm run build:developer-docs
```

产物位于 `dist/prime-cli-developer-docs-版本号.zip`，版本读取当前 `package.json`。重建会替换同名 ZIP；新增文档时确认包内相对链接、配图、skill references 与公开类型完整。

本地构建交互式开发技能需先生成同版本 CLI 包，再打包技能（Node.js 22+、Python 3）：

```sh
mkdir -p dist
npm pack --json --pack-destination dist > dist/pack.json
npm run build:skill-developer
```

源码中的技能保留 SKILL.md 与模板；`references/prime-cli/` 文档快照、`references/release.json` 和 `assets/packages/` 在临时目录中生成，避免把内嵌 `.tgz` 递归打入 CLI 包。产物是可导入的 `dist/prime-cli-skill-developer-版本号.zip`，不会通过普通 `prime-cli install-skill` 安装半成品开发技能。

本地验证连接器构建需 Chromium、Python 3 与中文字体（Linux 使用 `fonts-noto-cjk`）：

```sh
mkdir -p dist
npm pack --json --pack-destination dist > dist/pack.json
node scripts/workbuddy-bundle.mjs
```

可用 `CHROMIUM_BIN` 指定浏览器。当前脚本从 `docs/WorkBuddy 连接启元 Q1 和 T1 新手指南.html` 生成 PDF，自动替换安装包版本；本文重构后的 Markdown 是当前阅读入口，发布 PDF 内容仍需同步维护该 HTML。

Release 使用 `CI_JOB_TOKEN`；Runner 需支持 Package Registry 和项目内部 CA。更新日志读取祖先版本标签到当前标签的提交，默认调用 `qwen3.8-flash`；未配置密钥、模型失败或内容无效时回退完整提交列表。在 GitLab CI/CD Variables 设置 masked / protected 的 `RELEASE_NOTES_API_KEY`，关闭引用展开；可用 `RELEASE_NOTES_API_URL`、`RELEASE_NOTES_MODEL` 覆盖默认地址 `https://lingzhi.iprimebot.com/v1/chat/completions` 与模型。密钥不写入仓库。
