# 定点拍摄 · fixed_point_capture v0.3.0

> **说「拍三张」就拍三张。** 不说就拍一张。
> 快门那一下 LED 会闪，拍完告诉你拍好了几张。
> 还能当三脚架：定时拍一下午的花开、日落、装修进度。

## 更新记录

| 版本 | 变更 |
|---|---|
| v0.3.0 | 补齐三通道反馈：**快门 LED 白闪**、**表情**（聆听态/自信/喜悦/困惑，ID 取自 T1 Emotion 枚举表）、确认语念回理解结果；语音单张默认等 1.5s 让确认语说完；**修掉 `--delay` 被静默吞掉的 bug**（drift 出现负值就是它）。自检 89 项。 |
| v0.2.1 | 按 SDK 官方示例对齐两处会**静默失败**的实现：ASR/BMS 订阅 QoS 改成 `qos_profile_sensor_data`；抓帧调用超时改成 `max(16s, timeout_ms+1s)`；成功判定改成 `code 或 status 任一成功`。打包脚本新增版本一致性校验。 |
| v0.2.0 | 默认单张；语音解析张数/间隔/时长；一次运行一个会话；冷却只挡重复语句。 |
| v0.1.0 | 定时抓拍、会话落盘、双足左目翻正、电量/体积闸门。 |

这是四个影像技能里的**地基**。后面三个（变形转场 / 自动跟拍 / 环绕子弹时间）都要
「稳定取帧 → 按时间戳落盘 → 生成可合成清单」，只是触发方式从「语音/定时」换成
「变形事件 / 视觉伺服 / 轨迹进度」。

---

## 1. 本机就能跑（不需要 ROS2、不需要真机）

```bash
python3 tools/selftest.py                                     # 89 项逻辑自检
python3 main.py --sim                                         # 拍一张
python3 main.py --sim --voice --sim-say "拍三张;再来一张"       # 用假语音驱动
python3 main.py --dry-run --voice --sim-say "每隔2秒拍两张"     # 只看它理解成什么
```

仿真不是"永远成功"的假机器人：抓拍有 100~500ms 时延、电量会掉、
**双足形态下左目吐出来的原始帧是上下颠倒的**（所以翻转分支会被真正走到）。

## 2. 语音怎么说

| 你说 | 它拍 |
|---|---|
| 拍一张 / 来一张 / 拍照 | 1 张 |
| 拍三张 / 帮我拍五张照片 | 3 张 / 5 张 |
| 再来两张 | 2 张（**接在上一句后面继续同一个会话**） |
| 连拍 | 3 张（没给数字时的默认） |
| 每隔五秒拍一张 | 1 张，间隔 5s |
| 每 10 秒拍 3 张 | 3 张，间隔 10s |
| 拍十分钟 | 10 分钟延时（按 `--interval` 的间隔） |
| 拍一千张 | 截到 50 张，并播报"最多 50 张" |

中文数字（一/两/十二/二十三/一百）、阿拉伯数字、全角数字都认。
**不是拍摄相关的句子会被忽略**（"今天天气怎么样""这首歌叫什么"），不会误触。

## 3. 反馈：用户"看不见"拍照，全靠三个通道

| 时点 | 通道 | 内容 |
|---|---|---|
| 待命听指令 | 表情 | 聆听态 `250`（`loop_count=0` 无限循环），屏幕一看就在听 |
| 收到指令 | 表情 + 语音 | 自信 `240` + 「好，3 张」——**把理解结果念回去**，听错了能立刻喊停 |
| 按下快门 | LED | 白灯亮 `100ms`（`LED_WHITE_ON` → `LED_ALL_OFF`），当作机械快门声 |
| 拍完 | 表情 + 语音 | 中等喜悦 `18` + 「拍好了，3 张」（单张只说「拍好了」） |
| 拍失败 | 表情 + 语音 | 困惑 `130` + 「没拍成，相机没给画面」 |

表情 ID 全部来自《接口说明》"**T1机型 Emotion 枚举列表**"，不是猜的：
`10/13/15/18/19/20/21/22/23/60/90/102/130/230/240/250/260/270`。

两个设计细节：
- **闪光不在抓帧前 sleep**，而是"亮灯 → 抓帧 → 灭灯 → 补足最短亮灯时间"。这样暗房间里灯正好照在曝光期间，又不会把排程漂移推大。
- **反馈通道全部吞异常**。灯坏了、表情服务没起、TTS 挂了，照片照样拍得出来——反馈是锦上添花，不能变成新的失败点。

## 4. 真机运行

```bash
source /opt/ros/humble/setup.bash
source <sdk>/install/setup.bash
# 先确认机器人处于开发者模式（yamo mode edit → develop → basic）

python3 main.py                                     # 拍一张
python3 main.py --voice --delay 2                   # 听指令；说完先等 2 秒让你摆姿势
python3 main.py --voice --wake-word 小启            # 只响应带唤醒词的句子
python3 main.py --voice --voice-once                # 执行一条就退出
python3 main.py --interval 30 --duration 2h --tag 阳台日落
```

上板长期运行放持久化分区（`/tmp` 重启即失）：

```bash
python3 main.py --interval 10 --count 8640 --out /robot/userdata/sd/fixed_point_capture
```

## 5. 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--count` | **1** | 张数；写多少拍多少 |
| `--duration` | 无 | 延时拍摄总时长，如 `30m` / `2h`（与 `--count` 二选一） |
| `--interval` | `10` | 多张时的间隔，**必须 ≥1s**；支持 `30s` / `5m` |
| `--delay` | 语音单张 1.5s | 按下快门前等待；显式给了就按你的来 |
| `--no-flash` / `--flash-ms` | 开 / `100` | 快门闪光开关与时长（闪光会覆盖当前灯效，介意就关） |
| `--no-emotion` | 关 | 关掉表情播放 |
| `--voice` | 关 | 听语音决定张数/间隔/时长 |
| `--voice-timeout` | `30` | 单次等语音的超时，超时继续等 |
| `--voice-cooldown` | `2` | 挡"同一句话的重复识别"，换句话立刻生效 |
| `--wake-word` | 空 | 只响应包含该词的句子 |
| `--camera` | `head_stereo_left` | 或 `head_stereo_right` |
| `--rotate` | `auto` | 双足左目翻正：`exif`（无损）/`physical`/`none` |
| `--min-battery` | `20` | 电量下限，到线优雅收尾 |
| `--max-total-mb` | `2048` | 会话体积上限，超了停拍（不删） |
| `--out` | 板端 `/robot/userdata/sd/fixed_point_capture` | 素材根目录 |
| `--tag` | 空 | 会话目录后缀，便于认场景 |
| `--sim` / `--dry-run` / `--no-tts` | 关 | 仿真 / 只看计划 / 关播报 |

退出码：`0` 正常 · `2` 参数不合法 · `3` 取帧源初始化失败 · `4` 一帧没拍到 · `5` 语音模式一句指令都没执行。

## 6. 产物：一次运行 = 一个会话

```
<out>/20261113-143232_seq/
├── session.json     状态、参数、汇总（几条指令、几张、drift、体积、停止原因）
├── shots.jsonl      每帧一行，含触发它的那句指令
├── frames.csv       扁平表，给 Excel / ffmpeg
└── frames/
    ├── 00001_1794551540256.jpg
    └── 00002_1794551541176.jpg
```

`shots.jsonl` 里每行都带 `extra.command`：

```json
{"seq": 2, "shot_epoch": 1794551541.17, "drift_ms": 20.6, "exposure": 117,
 "gain": 17, "form": "quadruped", "flip": "none",
 "extra": {"command": "拍两张"}}
```

帧名是 `序号_毫秒时间戳`：**序号保证顺序，时间戳保证真实时刻**，延时合成本来就需要这两样。

```bash
ffmpeg -framerate 30 -pattern_type glob -i '<会话目录>/frames/*.jpg' \
       -c:v libx264 -pix_fmt yuv420p out.mp4
```

## 7. 安全设计（这个技能一行运动指令都不发）

- **零运动**：只读 `GetMcAction`，不下发 Action / 速度 / 关节。形态变化一律不管。
- **电量闸门**：`电量 ≤ 下限` 或 `按待机功耗估算结束时会掉到下限以下` 都收尾。
- **体积闸门**：超上限停拍，不删已有帧。
- **信号优雅退出**：`SIGTERM`/`SIGINT` 拍完当前帧即收尾——`process_manager` 停应用发的是 SIGTERM，
  不做这步 `session.json` 会永远停在 `running`。
- **翻不正也不丢帧**：翻转失败记 `flip="none(原因)"`，帧照样落盘。

## 8. 已知限制与坑

1. **1 fps 天花板**。`CaptureJpegImage` 是触发式服务，全链路 100~500ms，官方建议 ≤1fps。
   这是硬约束，要连续画面请改用 RTSP（`rtsp://<IP>:2554/live_head_stereo_left`）。
   `--timeout-ms` 默认 1000（接口文档的服务端默认值）；官方示例用的是 5000，
   如果真机上首次抓拍经常报超时，先把它调大。
2. **和内置 Agent 抢一句话**。`/aima/agent/asr_result` 是 agent 层的输出，你订阅它时，
   agent 自己也在听同一句"拍三张"。如果它抢先回了别的话，体验会乱。
   缓解：`--wake-word 小启`（句子里必须带唤醒词）或平台侧做意图绑定。
3. **冷却只挡重复，不挡连续**。「拍一张」×2 会被当重复识别挡掉；「拍一张」「再来一张」不会。
   这个语义如果不符合你的对话习惯，调 `--voice-cooldown`。
4. **"两张"这种省略句也算指令**（用户常这么回答"拍几张？"）。代价是"这张不好看"这类句子
   里有 数字+张 也会被认——用唤醒词可彻底避免。
5. **没有上传**。本技能只负责拍和落盘。片子进 App 相册/云端要靠平台侧影像能力（见下节）。
6. **单帧 50KB~1.5MB**。2 小时、10 秒一张 ≈ 720 帧 ≈ 300~1000MB，用 `--max-total-mb` 卡住。

## 9. 上板部署

```bash
python3 pack_rpk.py                          # 打包 + 字段/能力 ID 校验
python3 tools/rpk_precheck.py dist/*.rpk     # 用 PrimeConsole 的规则预检
# PrimeConsole 导入 .rpk → 看"原子能力"解析 → 部署 → 填参数启动
```

`tools/rpk_precheck.py` 是照着 PrimeConsole 自己的解析逻辑写的（规则从
`PrimeConsole/resources/app.asar` 里提取），它输出的就是 PrimeConsole 会显示的内容：
包名、版本、机型、自动扫出来的原子能力。**注意 PrimeConsole 不看 manifest.json**，
它读 `cfg/pkg.yaml` + 扫 `*.py` 里的调用。

开机自启（可选）：启动脚本放 `/robot/software/<模块>/bin/`，在
`/robot/software/process_manager/bin/cfg/*_soc*_config.yaml` 的 `apps` 段加条目，
模块名加进 `startup_stages` 第二阶段，重启后 `yamo em doctor` 看状态。

## 10. 待确认（上板前请务必核对，我这边没有平台文档）

| # | 不确定项 | 影响 | 怎么确认 |
|---|---|---|---|
| 1 | `.rpk` 里能否带第三方依赖（Pillow） | 影响 `--rotate physical`；`exif` 零依赖可用 | 部署后试 |
| 2 | 技能能否订阅 `/aima/agent/asr_result` | 语音模式能否成立 | 部署后 `ros2 topic echo` |
| 3 | 能否写 `/robot/userdata/sd/` 及配额 | 决定 `--out` 与 `--max-total-mb` | 部署后试写 |
| 4 | 七维校验里"运行时校验"的具体标准 | 可能被平台侧拦下 | 导入后看校验报告 |

> **已查清（不用再问平台）**：原子能力词表只有 9 个 ID——`vision.detect` / `arm.grasp` /
> `motion.preset` / `motion.emotion` / `motion.move` / `tts.speak` / `audio.capture` /
> `audio.play` / `led.control`。**相机取帧、电量、形态查询、ASR 订阅都不在词表里**，
> 它们通过原始 ROS2 服务/话题访问，PrimeConsole 的扫描也不会列出来（见 manifest 的 `ros2_extras`）。
> 这条结论来自 `app.asar` 里的扫描规则表，不是推测。

> `pack_rpk.py` 在 manifest 还留 `_TODO` 时**拒绝打包**，本地联调可 `--allow-todo`。

## 11. 代码结构

```
main.py          入口（main:run）：参数、计划、语音循环、会话、信号
src/plan.py      排程/电量/形态/翻转判定          —— 纯 Python，可测
src/voice.py     语音指令解析（中文数字、间隔、时长、上限） —— 纯 Python，可测
src/feedback.py  反馈编排：文案/表情 ID/闪光时序 —— 纯 Python，可测
src/store.py     会话目录、帧命名、清单、配额      —— 纯 Python，可测
src/frames.py    EXIF 无损翻转 / Pillow 物理旋转
src/sim.py       仿真取帧源（含硬件倒装与假语音脚本）
src/robot.py     ROS2 适配层（唯一 import rclpy 的地方：抓帧/形态/电量/ASR/TTS/灯带/表情）
tools/selftest.py 本机自检（89 项）
tools/rpk_precheck.py 复刻 PrimeConsole 的解析规则，打包前预检
pack_rpk.py      打包 + 字段/能力 ID 校验
```
