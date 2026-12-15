# QQ 私聊接入（默认关闭）

本机 OneBot v11 的 WebSocket 推送事件，Casper 通过 HTTP 调用同一账号的接口。只需小家和一个可信的兼容协议端。无需 QQ MCP、额外的模型、Tunnel 或公网端口。已用模拟端验证，尚未用真实 QQ 账号验收。非官方协议端可能影响账号使用。

## 本地配置

1. 用独立小号登录协议端。HTTP 服务监听 `127.0.0.1:3000`，WebSocket 服务监听 `127.0.0.1:3001/`，角色 Universal，消息格式 array。两个接口分别设置 Bearer 令牌。不要对公网开放。
2. 从项目根目录给 QQ 创建一个独立窗口。在完成数据库初始化后，执行下面的命令一次，记下输出的窗口 ID。也可以使用已有的本地专用窗口。

   ```powershell
   .venv\Scripts\python.exe -c "from app.services.conversation_history import create_conversation; print(create_conversation('QQ')['id'])"
   ```

3. 在本机 `.env` 填写 `.env.example` 末尾的设置。`CASPER_QQ_ACCOUNT` 填登录协议端的小号，`CASPER_QQ_PEER` 填唯一允许私聊的主号，`CASPER_QQ_CHAT` 填窗口 ID。HTTP 和 WS 令牌分别填入对应字段，不要把令牌贴到聊天或提交到仓库。
4. 确认主号可接收小家私人上下文后，将 `CASPER_QQ_ENABLED` 设为 `1` 并重启单实例小家。主号发一条纯文字验证，检查 QQ 和小家窗口各有一轮。设回 `0` 并重启即可停用。

## 行为和边界

- 只接收指定好友的纯文字。忽略群聊、其他账号、发送回显、图片和混合消息。每条独立生成，按顺序处理。先验证小号身份，发送各段前再核对。只发送文本段。
- 使用当前模型、人格、记忆及窗口的历史检索范围。主号可能看到私人内容，务必专用。禁止 Codex 工作委派。未接入自主外发、群聊或跨平台转发。不要在这个窗口混用网页手动待回复。
- SQLite 的 `qq_receipts` 按小号、主号和事件 ID 去重。只记录标识、时间、状态。生成和实际送达分开，`sent` 表示协议端确认接收。若状态为 `unknown` 或进程中断留下 `sending`，请先核对双方聊天记录，可能已经部分发出。失败事件不会自动重发。断线后会重新连接，不保证补回离线消息。
- 本机模拟测试运行 `.venv\Scripts\python.exe -m pytest tests/test_qq.py -q`。使用临时数据库和模拟模型，无需登录 QQ。
