# IM 配置与验收

先升级数据库，再启动 API 与 worker。在工作台「个人设置 → IM 连接」选择有使用权的已发布智能体；原有智能体「渠道」页同样支持绑定。所有密钥只在表单中输入并加密保存。

| 平台 | 准备与接入 | 本人绑定 |
|---|---|---|
| 微信 | 选择微信并创建连接，使用账号具备的 iLink 入口 | 扫码确认；过期后在原连接重新扫码 |
| 企微智能机器人 | 在企微配置 API 模式长连接，填写 Bot ID 与 Secret | 获取绑定码，私聊发送；按企业策略可能待管理员审核 |
| 企微自建应用 | 管理员先登记该智能体的应用并配置现有企微加密回调 | 使用已关联的企业成员身份，无须个人认领码 |
| 钉钉 | 创建应用机器人，发布并启用 Stream，填写 Client ID 与 Client Secret | 获取绑定码，使用企业成员账号私聊机器人 |
| 飞书 | 自建应用开启机器人，申请接收/发送私聊消息权限，订阅 `im.message.receive_v1`；填写 App ID、App Secret、Verification Token、Encrypt Key，并配置界面显示的 HTTPS 回调地址 | 获取绑定码并私聊机器人 |
| QQ | 官方开放平台创建机器人并开通 C2C 消息，填写 App ID 与 App Secret；默认在平台配置界面显示的 HTTPS 回调地址；选择兼容网关时账号必须具备网关接入资格 | 获取绑定码并私聊机器人 |

钉钉回复使用应用机器人单聊 OpenAPI，需要相应接口权限及应用可见范围；企微机器人与 QQ 回复受平台上下文和回复时间窗口限制。飞书使用加密事件回调，本地运行需提供受保护的 HTTPS 入口或部署到可访问服务；使用正常登录认证，不能公开暴露开发认证模式。

同一机器人只能有一个已认领的连接；企业维护者可创建共享入口，员工在个人设置选择智能体后，直接在共享入口卡片获取本人的绑定码，无需填写机器人密钥。共享入口的“解绑本人账号”只影响当前成员。若要更换凭据或默认智能体，删除旧连接并重新创建；原聊天记录保留在工作台。微信扫码只用于平台开放的机器人连接能力，不表示托管整个个人微信。

## 验收清单

目前已实现协议与自动化测试，以下真实平台项目需在具有对应账号和权限的环境逐项执行：

- 扫码或绑定码完成本人绑定，第二个账号不能冒用；重新认领时旧码失效。
- 两位用户分别使用自己的连接访问同一智能体，工作台显示独立会话；确认各自的技能与资源权限。
- IM 连续两轮、Web 续聊、IM 再续聊，历史一致；Web 回复不自动发送到 IM。
- 服务重启、网络断开、重复投递、接收后故障、发送结果未知，各自符合恢复与去重规则。
- 解绑、策略关闭、成员停用、智能体撤权后停止执行和回投。
- 审批提示、审批后最终回复、超长回复及平台回复时效。

验收前不得把五个平台标记为已完成真实服务验收。

官方入口：[企业微信智能机器人接入](https://developer.work.weixin.qq.com/document/path/101463)、[钉钉 Stream SDK](https://github.com/open-dingtalk/dingtalk-stream-sdk-python)、[飞书事件接收](https://open.feishu.cn/document/event-subscription-guide/callback-subscription/receive-and-handle-callbacks)、[QQ 接口鉴权](https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/interface-framework/api-use.html)。

QQ 默认使用官方签名 Webhook；每次请求（含地址校验挑战）均校验 Ed25519、时间窗口及 App ID。兼容网关仅供仍具备相应接入资格的账号选择，不能据此承诺所有新账号均可免公网接入。参考 [腾讯 botgo Webhook 实现](https://github.com/tencent-connect/botgo/blob/master/interaction/webhook/webhook.go)。
