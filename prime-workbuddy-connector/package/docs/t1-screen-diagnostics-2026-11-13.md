# T1 图片显示故障排查

日期：2026-11-13（Asia/Shanghai）。分支：`codex/robot-screen-diagnostics`。使用本机 `/Users/user/.prime-cli/t1.json`，目标 T1 地址 `172.31.13.48`，SN 尾号 `1577`。显示组件为原厂 `display_ui`，构建分支 `release-v1.4.1.4`、提交 `cb2415c5`。

## 问题与根因

`qiyuan_show_image` 的屏幕前置检查要求 EmAppService 返回 `State_RUNNING`。这台固件的屏幕由 systemd 独立启动，EmAppService 返回 `State_IDLE/pid=-1`，因此 CLI 报“原生屏幕服务未运行”，在上传和播放前就退出。

实机证据：`display_ui.service` 为 `active/running`，MainPID `1248`，`NRestarts=0`；进程命令为 `flutter-pi --release -r 180 display_ui`，cgroup 属于原厂 `display_ui.service`。端口 18080 的服务身份为 `Display UI HTTP Server`，`/api/status` 返回 `running`。DRM 输出为 HDMI-A-1，活动平面来自 Flutter，分辨率 480×272、60 Hz，背光当前值 200。

用户报告另起显示进程后出现“四只眼睛、频闪”。这与多个播放器争用同一 DRM 输出的情况相符。本轮采样只发现原厂的一个 `flutter-pi`，没有通过另起渲染进程复现该现象。

## 修复

- 保留原有运行中应用管理器路径；PID 必须对应唯一的 `display_ui` 渲染进程。
- 对实测的 `State_IDLE/pid=-1` 状态，只在 systemd 为 `active/running`，MainPID、进程目标及 cgroup 均匹配时接受现有服务。
- 发现零个或多个 Flutter 渲染进程、进程归属不匹配、HTTP 未就绪或应用查询被拒绝时，停止提交播放请求，并在错误回执中保留诊断信息。
- 图片继续转换为无声 H.264 MP4，上传到原有独立目录，通过现有 `/PlayEmotion` 接口以 priority 0、loop_count 1 播放。CLI 不启动新的显示播放器。

## 验证

修复后实机 `qiyuan_screen_check` 返回 `ready=true`，`display_runtime_source=systemd`，唯一渲染进程仍为 PID `1248`，启动时间标记 `1966`。

使用本地生成的 480×272 四色测试图进行了图片显示测试：

| 请求 | 接口与日志结果 |
| --- | --- |
| 8 秒，16:54:20 | `/PlayEmotion` 返回 code 0、success true；随后 16:54:23 的外部 `/PlayDefaultEmotion` 请求提前恢复原厂表情 |
| 15 秒，16:54:55 | 原厂进程开始播放上传文件，16:55:11 回到默认表情 |
| 30 秒，16:55:46 | 原厂进程开始播放上传文件，16:56:16 回到默认表情 |

因此 `duration_seconds` 是媒体时长，原厂交互仍可提前接管；成功回执不能保证图片一直显示到时长结束，也不能代替现场观察。测试前后原厂服务 PID 保持 `1248`，`NRestarts=0`。本次测试没有提交身体动作。

新增 9 项离线回归覆盖状态误报、真实停机、多渲染进程、PID/归属不匹配、HTTP 未就绪、应用查询拒绝、原厂图片与恢复接口，以及重启/拒绝回执不重发。全部 Python 回归 91 项、Node 回归 78 项通过，`git diff --check` 通过。

用户随后确认实体屏幕已恢复正常。修复随 CLI 2.1.13 交付；已安装的旧版 CLI 需升级获得此修改。

## 2.1.14 后续简化

应用管理器已降为可选诊断。IDLE、PID 与渲染器不同、查询拒绝或超时均不会阻断已核对的原厂 HTTP 与 systemd unit。唯一渲染进程及服务归属仍为必需检查，继续通过同一 `/PlayEmotion` 接口显示图片。

除原设备的 `display_ui.service`，也支持实机确认的 `display_ui.scope`：当前保存配置已改为 SN 尾号 0133，该设备 Flutter PID 2848 属于 active/running 的 `/robot_interaction.slice/display_ui.scope`，以 ControlGroup 核对归属。应用管理器上报 PID 2804，而实际 Flutter 为 2848；只读屏幕检查通过，未播放新图片。新增离线回归覆盖 scope 归属错误与管理器超时。

## 2026-11-14：图片自动方向实机验证

使用当时本机 `/Users/user/.prime-cli/t1.json` 中的 T1：地址 `172.31.9.226`，SN 尾号 `0133`，固件 `qy2501_2_v2d2-soc0-v1.0.1.3-R-202610201910`。机器人回报稳定双足 `BIPED_LOCOMOTION_WBC`，唯一原厂渲染进程 PID `2806` 属于 `display_ui.scope`，启动参数为 `flutter-pi --release -r 180 display_ui`。

用红色 TOP、蓝色 BOTTOM 和向上箭头的 480×272 测试图分别验证双足与四足，每次媒体时长 60 秒。双足额外旋转 180° 时，用户现场报告上下颠倒；去掉额外旋转后，用户确认“这次方向正确”。随后通过 `qiyuan_transform` 切换四足，原厂联动任务回报身体变形完成、摄像头到位，终态为 `QUADRUPED_LOCOMOTION_DEFAULT`、status 100。四足额外旋转 180° 也被用户报告倒置；去掉后，用户确认“这次四足方向正确”。所有显示请求均由同一原厂渲染进程受理，PID `2806`、启动标记 `3294` 保持不变。

| 实机形态 | CLI 额外旋转 | 原厂接口 | 用户现场结果 |
| --- | --- | --- | --- |
| 双足 WBC | 0° | code 0、success true | TOP 在上、箭头向上，方向正确 |
| 四足行走默认 | 0° | code 0、success true | TOP 在上、箭头向上，方向正确 |
| 四足切回双足 WBC（最终版本复测） | 0° | code 0、success true | 用户再次确认方向正确 |

最终实现保持两种形态下的图片原方向（只处理图片自身 EXIF），复用原厂 `display_ui` 的屏幕方向处理，不再按形态添加旋转，也不从 `flutter-pi -r 180` 推导额外补偿。SDK 所述双足 180° 翻转针对 `head_stereo_left` 摄像头帧，不能套用于 `PlayEmotion` 屏幕媒体。工具实时读取 `GetMcAction` 并在播放前复查，回执包含实际形态、额外旋转 0° 和 `orientation_managed_by=native_display_ui`。准备期间形态改变或变形尚未稳定时停止提交。此次现场确认仅覆盖这台设备及固件，其他固件的屏幕行为需以实际渲染服务为准。

依用户要求完成四足后再次站起复测：`qiyuan_transform target=biped` 原厂联动任务回报完成，终态为 `BIPED_LOCOMOTION_WBC`、status 100，摄像头到位 90°。最终版本再次显示同一张 60 秒测试图，回执识别 `mode=biped`、图片额外旋转 0°、原厂接口 code 0/success true，用户现场确认“方向正确”。至此完整覆盖双足 → 四足 → 再双足，测试结束保持双足站立。
