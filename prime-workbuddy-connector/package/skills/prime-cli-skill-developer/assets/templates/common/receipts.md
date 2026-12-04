# 回执规则

- CLI 检查退出码、外层 ok 和 result；Node API 成功返回 result，失败通过 ToolError 提供 code、issues、result、request_id 等字段。
- 语音 accepted=true 表示已受理，不能据此宣称播报完成。动作按具体 completion 回执判断；Session RETURNED 仅表示请求回执已返回。
- batch 按输入顺序返回逐项结果，但不是通用顺序执行器或回滚事务；检查每项 ok 与 skipped，不能把失败项单独补发。
- 超时、断线或 UNKNOWN 时保留 request_id，按同一型号和配置查询 `prime-cli session request-status 请求ID`；没有记录也不能直接作为重发依据。
- 显式动作与语音组合时关闭讲话默认 gestures。T1 的相关动作按本次现场确认要求传 scene_clear；不会由拍摄画面替代用户确认。
- 持续媒体任务只停止自己拥有的消费者；CLI 退出和客户端 close 不表示共享会话或其他后台任务已停止。
