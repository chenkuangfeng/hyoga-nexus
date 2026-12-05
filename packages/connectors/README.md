# IM 连接器

将外部平台的文字私聊转换为统一输入，并把平台会话中的助手回复投递回原入口。身份、智能体权限、会话和消息正文由 platform 管理；连接器不包含智能体执行循环。

支持的协议实现：微信 iLink 长轮询、企业微信自建应用与智能机器人、钉钉 Stream、飞书加密事件回调、QQ 官方签名回调与兼容网关。真实账号开放权限、网络条件与回复窗口需按平台验收。

在工作台「个人设置 → IM 连接」选择已发布智能体，填写平台凭据后扫码或认领。API 与 worker 需使用相同的凭据加密主密钥；数据库先执行 `uv run alembic -c alembic.ini upgrade head`。

## 模块结构

- `common/im.py`：标准文字私聊消息与安全错误。
- `common/bots.py`：企微机器人、钉钉、QQ 网关与签名回调协议及飞书回复 API。
- `common/websocket.py`：固定 TLS 端点的有界 WebSocket 传输。
- `wechat/ilink.py`：扫码、长轮询与文字回复。
- `wecom/client.py`：企业微信自建应用 API。

文档：[需求](docs/requirements.md)、[设计](docs/design.md)、[平台配置与使用](docs/setup.md)。

询问用户（ask_user）在所有已接入文字私聊渠道使用编号文本回退，可直接回复编号、选项文字或自定义答案；连续问题与执行恢复由平台持久化处理，执行审批仍在工作台完成。操作示例见 [接入说明](docs/setup.md#在-im-内回答智能体问题)。
