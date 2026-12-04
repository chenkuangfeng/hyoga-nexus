# 验证记录

## 2026-12-04 SenseNova Chat 输出预算参数

- 核对 OpenSenseNova/SenseNova6.8/API_CN.md：token.sensenova.cn/v1/chat/completions、sensenova-6.8-flash-lite 和 max_tokens 的官方调用方式；对照 WeKnora providers/generic.go 的 MaxTokensField 映射。
- 适配器只对精确 SenseNova 主机替换输出上限参数，探测与实际调用共用，其他端点不改变。不自动切换协议，不自动重试被拒请求，不发送两份输出上限。
- 本地 nexus.db 未查到该模型档案，没有用户环境的协议、上游 HTTP 状态/原始拒绝原因及可用凭据，因此未做真实接口调用。该修正针对已确认的请求字段差异，不能据此断定当前拒绝的唯一根因或声称连通成功。
- 本次按小范围修改规则仅做源码与 Git 差异检查，未运行测试、类型检查或构建。

## 2026-12-04 企业模型发现与名称下拉

- uv run --locked pytest tests/test_model_discovery.py tests/test_model_settings.py -q：36 项通过。覆盖标准列表清洗/去重、空结果、1000 ID 限额、响应体上限、Anthropic 同源有界分页、稳定错误、企业管理权限、个人/跨企业供应商拒绝、原地址已存 Key 复用、改地址必须替换 Key，以及发现不保存模型或供应商草稿。
- pnpm --filter @nexus-web/core exec tsx --test src/api/enterprise-models-discovery.test.ts：2 项通过，验证企业路径、无需模型名、保存凭据不回显、替换 Key 和目录 DTO 校验。
- 真实 Vue/TDesign 的 ModelEditorDialog.browser.test.mjs：1 项通过。包括名称为空直接获取、自定义供应商空目录手动输入、成功选择并保留当前名称、失败/空目录提示、地址变化后的迟到响应忽略、375px 无页面横向溢出，以及编辑时复用已存凭据。业务编辑器、抽屉与组件未替换，网络 API 模块为明确模拟；不能替代真实服务验收。
- vue-tsc --project enterprise/node_modules/.cache/nexus-types/model-discovery.check.json --noEmit 通过：继承企业 strict 配置，检查真实改动组件/API 源码闭包，其他公共组件使用现有真实声明。配置位于 ignored 缓存，不修改业务类型配置或引入替身类型。
- git diff --check 通过；六语言新增发现文案。按仓库按风险选择验证的规则，未运行无关全量测试或完整双应用生产构建。真实供应商 /models 支持及连通性需要部署环境验证；不支持时保留手动填写。
- 原提案完整构建与整页验收未完成项保持原状，不提前归档。
