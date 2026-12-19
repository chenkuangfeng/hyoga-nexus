# 渠道接入与投递

- **新建渠道分类**：个人端提供微信、QQ、Telegram；企业端提供企业微信、钉钉、飞书、Lark、Slack、Mattermost、云之家，前后端一致限制跨分类新建。历史连接保留原归属并可编辑；企业成员在个人 IM 的企业机器人区域绑定自己的身份。
- **渠道与个人绑定**：`agent_channels` 关联一个智能体；微信、QQ、Telegram 的个人连接仅服务已验证绑定者，企业入口由维护者接入，员工单独绑定身份。`personal_binding` 区分个人连接与共享企微自建应用；个人列表不暴露他人的绑定，管理员可通过总览治理。企微机器人、钉钉、飞书、Lark、Slack、Mattermost、云之家支持一个共享入口由多成员分别认领，`channel_member_bindings` 映射实际发送者；一个机器人仅有一个已认领连接，避免重复消费者。企业外部渠道策略与企微审核继续生效。
- **统一会话**：IM 与 Web 共用 Session、Message、Run 与事件；入站通过 `create_run` 提交，以真实用户身份加载技能和资源。`channel_session_bindings` 映射渠道、聊天、用户；Web 可继续该会话，只有 IM 来源 Run 创建回投任务。
- **IM 会话切换**：已授权成员通过 `/new`、`/clear` 或“新建会话”立即创建并切换当前聊天的新会话，`/help` 查看规则；命令不提交 Run。每天按北京时间跨日后的下一条消息自动切换，旧任务或回投未结束时延后。Session 与当前渠道映射同事务创建；旧历史保留，手动切换后旧任务不再回投当前聊天。
- **接收与回复**：加密 Inbox、处理租约及 Run 幂等键支持故障恢复；投递通过条件更新领取并复核权限，未知发送结果不盲目重试。等待审批/输入的提示与最终回复分别记账，平台投递序号区分阶段。完整正文留在会话，回复超过 1800 个 UTF-8 字节时提示查看工作台。
- **平台传输**：微信 iLink 长轮询，企微智能机器人 WebSocket、钉钉 Stream、QQ C2C 签名回调（默认）与兼容网关，飞书加密签名 HTTPS 回调；共享企微应用沿用加密回调。主动连接受 90 秒数据库租约保护，失租取消；微信过期可重新扫码。首期文字私聊，真实账号验收尚待执行。配置与边界见 [连接器设计](../design.md) 和 [接入说明](../setup.md)。
- **企业微信自建应用**（E3，`wecom/`）：每家企业绑定一个企微企业（`tenant_wecom_corps`），登记多个自建应用（`tenant_wecom_apps`，用途 `workspace` / `admin` / `agent`）。应用主页 `/wecom/apps/{id}/entry` 在企微内免登，扫码登录经 `/api/v1/auth/wecom/qr?enterprise_code=`；已同步的成员首次进入自动开户（`contributor`）。通讯录由扫码登录应用的密钥读取（只含其可见范围），每天同步一次，或在请求或回调后尽快同步；部门写入 `org_units`（`source = wecom`），成员写入 `wecom_members`；被删除或移出范围的成员撤销企业成员身份（owner 除外），资产不动。回调 `/api/v1/integrations/wecom/{tenant}/callback` 先验签解密再处理。

## 参考实现

LobeHub 渠道适配器的组织方式（`chat-adapter-*`）；Octop `infra/gateway/`（多 IM 通道归一为同一处理链路，渠道内审批 `gateway/hitl/`）；octop-gateway（`channel.py` 渠道抽象、`manager.py` 按会话合批、`constraints.py` 平台限制与限流、`push_routing.py` 主动推送路由、`channels/wecom.py`、`channels/feishu.py`、`channels/dingtalk.py`、`channels/telegram/delivery.py` 只在明确拒绝时重试、`channels/telegram/policy.py` 先准入再取媒体）。

LobeHub（`chat-adapter-*` 的组织方式）；DeepSeek Super-agent（事件两级过滤、Thread 订阅）；Octop（`infra/gateway/` 多 IM 通道归一为同一处理链路、`gateway/hitl/` 渠道内审批、`infra/cron/` 定时任务）；octop-gateway（`channel.py` 渠道抽象、`manager.py` 按会话合批、`constraints.py` 平台限制与限流、`push_routing.py` 主动推送路由、`channels/wecom.py`、`channels/feishu.py`、`channels/dingtalk.py`、`channels/telegram/delivery.py` 只在明确拒绝时重试、`channels/telegram/policy.py` 先准入再取媒体）。
