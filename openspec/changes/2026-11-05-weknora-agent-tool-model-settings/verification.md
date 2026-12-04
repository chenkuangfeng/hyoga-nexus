# 验证记录

## 2026-12-04 SenseNova Chat 输出预算参数

- 核对 OpenSenseNova/SenseNova6.8/API_CN.md：token.sensenova.cn/v1/chat/completions、sensenova-6.8-flash-lite 和 max_tokens 的官方调用方式；对照 WeKnora providers/generic.go 的 MaxTokensField 映射。
- 适配器只对精确 SenseNova 主机替换输出上限参数，探测与实际调用共用，其他端点不改变。不自动切换协议，不自动重试被拒请求，不发送两份输出上限。
- 本地 nexus.db 未查到该模型档案，没有用户环境的协议、上游 HTTP 状态/原始拒绝原因及可用凭据，因此未做真实接口调用。该修正针对已确认的请求字段差异，不能据此断定当前拒绝的唯一根因或声称连通成功。
- 本次按小范围修改规则仅做源码与 Git 差异检查，未运行测试、类型检查或构建。
