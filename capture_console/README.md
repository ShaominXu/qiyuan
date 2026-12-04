# 定点拍摄控制台

用 SSH 私钥连接机器人（默认 `run@172.168.52.60`，`robot_key/QY02BCH2610100762_soc0/id_ed25519`），
提供一个只在本机监听的网页：

- 点按钮拍照（单张 / 连拍 / 定时，可选快门闪光、表情、语音播报）
- 浏览并查看已拍照片（从机载 `/robot/data/fixed_point_capture` 读取，不录像、不落地缓存）

> 当前版本暂不含实时摄像头画面（机载 RTSP 为单客户端、易与机器人自带屏幕抢占），
> 后续需要再单独接入。

## 启动

```sh
.venv/bin/python capture_console/server.py
```

打开 <http://127.0.0.1:8766>。

可选参数：

```sh
.venv/bin/python capture_console/server.py --port 8766 --host 172.168.52.60 --username run
```

`--no-autoconnect` 可关闭启动时自动连接。

## 说明

- 服务仅监听 `127.0.0.1`，带 Host/Origin 校验和随机请求令牌，请勿反向代理到公网。
- 机载技能位于 `/home/run/fixed_point_capture`，本目录不复制技能代码；
  `skills/fixed_point_capture/src/robot.py` 已修复该机器人 SDK 缺 `AsrResult` 消息的问题
  （语音为可选功能，缺失时不再拖垮非语音拍照），并放宽抓帧服务等待时间。
