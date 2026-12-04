# 强依赖：将 Prime CLI 安装为 Node 模块

[skill 开发总览](README.md) · [弱依赖指南](weak-dependency.md) · [全部同名工具函数](../../工具清单.md)

执行链：**用户 → agent / skill → 自己的 Node.js 业务入口 → Prime CLI 公共 API → 机器人**。业务程序依赖 Prime CLI 源码实现提供的函数，在自己的项目中管理进度、业务判断、错误、取消和设备生命周期。

## 1. 作为项目依赖安装

需要 Node.js 22+。当前包 `private: true`，通过可信的 GitLab Release `.tgz` 或源码打包安装；不假定公共 npm registry 提供 `npm install prime-cli`。

```sh
mkdir robot-quiz
cd robot-quiz
npm init -y
npm install --ignore-scripts /绝对路径/prime-cli-2.1.17.tgz
```

安装后使用 `.mjs` 文件，或在自己项目的 `package.json` 中设置 `"type": "module"`。将版本与 `package-lock.json` 固定；在团队制品库保存对应安装包，避免 lockfile 指向只在开发者电脑存在的路径。

若从可信源码构建，先在 Prime CLI 根目录运行 `npm ci --ignore-scripts`、`npm pack`，再在业务项目安装生成的 `.tgz`。使用项目本地 CLI 配置设备：

```sh
npx --no-install prime-cli setup --model q1 --settings /绝对路径/quiz-q1.json
npx --no-install prime-cli session start --model q1 --settings /绝对路径/quiz-q1.json
```

交互 setup 会询问 IPv4、SN、私钥路径，并准备 Python 与认证。Windows 路径与口令流程见[用户安装文档](../../user/installation.md)。API 本身不提供交互 setup / auth，实际函数调用需要已配置的 SSH、Python 和设备身份。

## 2. 已公开的上层接口

包根只导出 `createClient` 与 `ToolError`。`exports` 另允许读取 `prime-cli/package.json`。应用应通过公共入口调用工具；`src/` 和 `components/` 是内部实现，没有开放可供外部导入的子路径。需要新能力时先扩展项目工具层，不直接依赖内部 handler 的配置全局变量。

```js
import {createClient, ToolError} from 'prime-cli';
```

| 接口 | 签名 / 返回 | 用途与边界 |
| --- | --- | --- |
| `createClient` | `await createClient({model?, settings?})` → `PrimeClient` | 型号为 `q1` / `t1`，配置发现与 CLI 一致；创建时选定配置 |
| `robot.model` / `robot.settings` | 只读型号 / 配置绝对路径 | 记录客户端所绑定的目标 |
| `robot.listTools()` | `ToolSummary[]` | 同步返回规范工具名、title、description、annotations；无需设备配置 |
| `robot.describeTool(name)` | `ToolDescription`，含 `inputSchema` | 同步查询参数；兼容别名解析到规范名称；未知工具抛 `ToolError` |
| `robot.callTool(name, args?, options?)` | `Promise<ToolResult>` | 动态调用当前型号的工具 |
| `robot.<工具名>(args?, options?)` | `Promise<ToolResult>` | 每项 CLI 工具对应的同名上层函数 |
| `robot.tools[工具名](args?, options?)` | 同上 | 动态分派使用的只读函数表，包含兼容别名 |
| `robot.qiyuan_batch({calls}, options?)` / `robot.batch(...)` | batch 原始 result | 调用批次；不是通用队列或事务 |
| `robot.close()` | `Promise<void>` | 禁止新调用，等待已提交调用完成，再释放 Worker；可重复调用 |
| `ToolError` | `Error` 子类 | 保留 code、issues、result、request_id 等诊断字段 |

### 全部机器人接口函数

每项规范工具都是函数，不需要为每种能力另找 SDK 入口。[完整工具清单](../../工具清单.md)逐项列出 Q1 的 36 项、T1 的 49 项与关键参数；调用形式统一为 `(args = {}, options = {})`。

| 函数组 | 代表性上层函数 | 用途 |
| --- | --- | --- |
| 查询 | `qiyuan_get_robot_state()`、`qiyuan_get_network_state()` | 身份与网络，T1 另有运动 / Wi-Fi 等查询 |
| 语音 | `qiyuan_speak_text({text, gestures})`、`qiyuan_ask_question({question, timeout_seconds, quick_reply})` | TTS、文件朗读与一次问答 |
| 原厂动作 | Q1 `qiyuan_q1_native_action({action})`，T1 `qiyuan_native_action({action, scene_clear})` | 动作预设；Q1 也支持通用 native_action 别名 |
| Q1 控制 | `qiyuan_q1_turn({turn})`、`qiyuan_q1_move_distance({direction, distance_m})`、`qiyuan_q1_show_emotion({emotion})` | 转向、短移、点阵表情 |
| T1 控制 | `qiyuan_transform({target})`、`qiyuan_set_posture(...)`、`qiyuan_move(...)`、`qiyuan_align_head_camera(...)` | 变形、姿态、移动、头部校正 |
| 相机 / 媒体 | `qiyuan_video_start()`、`qiyuan_get_camera_frame()`、`qiyuan_camera_snapshot({output})`、`qiyuan_play_audio({file_path})` | 视频、帧、截图、文件音频 |
| 持续任务 | `qiyuan_start_auto_greeting(...)`、`qiyuan_virtual_camera_start()`及各自 status / stop | 本机组件管理的持续任务 |
| 组合 | `qiyuan_batch({calls})` | 全量参数和资源冲突检查，结果按输入顺序返回 |

同名工具函数与 CLI 使用同一 schema、默认值和 handler，返回 CLI 外层回执中的 **result**，不再包装 `{ok:true,result}`。接口定义见仓库 [`index.d.mts`](../../../index.d.mts)。CommonJS 可用 `const {createClient} = await import('prime-cli')`；具体参数以 `describeTool` 的 JSON Schema 为准，当前 TypeScript 参数 / 结果类型为 `Record<string, unknown>`，不是逐工具的精确结构类型。

辅助 CLI 命令 `setup`、`auth`、`session start/status/stop/request-status`、`listen-voice`、`cleanup-voice`、`install-skill` 没有对应公共客户端方法。API 的 `signal` 是工具级取消信号，不是全局 Session 取消接口；需要账本查询时使用同一配置的 CLI `session request-status`。需要持续 ASR 流的应用目前可管理 `listen-voice` 子进程，但不能调用不存在的 `robot.listenVoice()`。

## 3. 最小调用与错误处理

```js
import {createClient, ToolError} from 'prime-cli';

const robot = await createClient({model: 'q1', settings: '/绝对路径/quiz-q1.json'});
try {
  console.log(robot.listTools());
  console.log(robot.describeTool('qiyuan_speak_text').inputSchema);
  const state = await robot.qiyuan_get_robot_state();
  const speech = await robot.tools.qiyuan_speak_text({text: '你好', gestures: false});
  console.log({state, speech});
} catch (error) {
  if (!(error instanceof ToolError)) throw error;
  console.error({code: error.code, message: error.message,
    issues: error.issues, result: error.result, request_id: error.request_id});
  // 结果未知时保存 request_id 并查询，不自动重新调用。
} finally {
  await robot.close();
}
```

CLI 参数校验失败、工具执行异常或 result 的 `ok:false` 都使 API Promise 拒绝。可识别 code 包括 `UNKNOWN_TOOL`、`SETTINGS_NOT_FOUND`、`INVALID_TOOL_ARGUMENTS`、`TOOL_FAILED`、`CLIENT_CLOSED`、`WORKER_ERROR`、`WORKER_EXITED`，其他异常可能为 `TOOL_ERROR` 或底层错误码。`issues` 保留参数校验详情，`result` 保留工具业务失败回执；`request_id` 在可提供时返回，不能假定每个错误都有。

应用应脱敏后记录诊断信息。API 不输出 CLI JSON 回执，不修改宿主的设备环境变量和退出码，也不启动终端 CLI；内部仍可能使用 Python 组件和 Session Service。

`createClient` 在 try 之前失败时没有客户端可关闭。创建时无需设备配置即可查询元数据，实际调用缺配置会报 `SETTINGS_NOT_FOUND`。

## 4. 强依赖示例：带进度保存的语音闯关

下列脚本由业务程序控制题目、评分和持久进度，skill 负责按用户意图调用脚本。保存为业务项目的 `quiz.mjs`；使用 `node quiz.mjs /绝对路径/quiz-q1.json ./quiz-progress.json` 运行。进度文件属于自己的业务状态，别放入 Prime CLI 会话目录。

```js
import {readFile, writeFile, rename} from 'node:fs/promises';
import {createClient, ToolError} from 'prime-cli';

const [settings, progressFile] = process.argv.slice(2);
if (!settings || !progressFile) throw new Error('Usage: node quiz.mjs SETTINGS PROGRESS');
const questions = [
  {text: '中国的首都是哪里？', answer: '北京'},
  {text: '一加一等于几？', answer: '二'},
];
let progress = {next: 0, score: 0, phase: 'idle'};
try { progress = JSON.parse(await readFile(progressFile, 'utf8')); }
catch (error) { if (error.code !== 'ENOENT') throw error; }
if (progress.phase !== 'idle') {
  throw new Error('上一轮问答可能已提交，请核对保存的回执后恢复进度，不能自动重问。');
}
const save = async () => {
  const temp = progressFile + '.tmp';
  await writeFile(temp, JSON.stringify(progress, null, 2), 'utf8');
  await rename(temp, progressFile);
};
const robot = await createClient({model: 'q1', settings});
try {
  while (progress.next < questions.length) {
    const question = questions[progress.next];
    progress.phase = 'submitted';
    await save(); // 在发问之前持久化，崩溃后不自动重复问答。
    const result = await robot.qiyuan_ask_question({
      question: question.text, timeout_seconds: 20,
      quick_reply: '收到', gestures: false,
    });
    const answer = String(result.answer ?? '').trim();
    if (answer.includes(question.answer)) progress.score++;
    progress.next++;
    progress.phase = 'idle';
    progress.lastAnswer = answer;
    await save();
  }
  console.log({completed: true, score: progress.score});
} catch (error) {
  progress.error = {message: error.message,
    ...(error instanceof ToolError ? {code: error.code, request_id: error.request_id} : {})};
  await save();
  throw error; // 保存诊断后结束，恢复由业务核对，不自动重试。
} finally {
  await robot.close();
}
```

该示例展示 API 和持久进度的组合，评分仅作演示；业务可替换成自己的答案判定。单个进度文件由一个进程管理。`submitted` 在网络提交前写入，是保守的恢复标记；异常时需核对请求账本与业务进度，不能把它当成机器人已执行的证据。快速反馈“收到”仅表示已收到回答。

业务 skill 的说明可写为：“用户要求开始闯关时，运行项目 `quiz.mjs`，传入已确认的设备配置和进度文件；报告成绩。若脚本提示上一轮可能已提交，保留记录并查询，不删除进度重新开始。”这与 agent 临时逐题发 CLI 命令的弱依赖方式不同。

## 5. 多设备、超时与生命周期

每个客户端在独立 Worker 中选定型号、配置和连接状态，同一 Node 进程可同时使用 Q1、T1 与多台同型号设备。可对独立设备并发查询；同一机器人的写操作仍应按资源与业务顺序安排，不能把 `Promise.all` 当作冲突检查器。

```js
const clients = [];
try {
  clients.push(await createClient({model: 'q1', settings: '/绝对路径/q1.json'}));
  clients.push(await createClient({model: 't1', settings: '/绝对路径/t1.json'}));
  const states = await Promise.all(clients.map(robot => robot.qiyuan_get_robot_state()));
  console.log(states);
} finally {
  await Promise.all(clients.map(robot => robot.close()));
}
```

工具函数的第二个参数是 `{signal?: AbortSignal, timeoutMs?: number}`；普通工具默认 120000 毫秒，问答 / batch 默认 300000 毫秒。timeoutMs 为 1～2147483647 的整数：

```js
const controller = new AbortController();
const answer = await robot.qiyuan_ask_question(
  {question: '你想聊什么？', gestures: false},
  {signal: controller.signal, timeoutMs: 300000},
);
```

业务需要取消时调用 `controller.abort()`；提交前取消可阻止调用，提交后取消和超时沿用具体工具的处理，可能继续等待原回执，不保证立即停止物理任务，也不自动重发。无配置、未知工具、非法超时值和已取消信号可能在 Worker 执行前报错。

`close()` 等待已提交调用而非强行中断。共享 SSH 服务和后台音视频等任务继续运行；通过对应的停止工具结束业务拥有的任务，之后关闭客户端。配置变更需重建客户端；Session 实例变化的处理见[维护指南](../maintenance.md)。
