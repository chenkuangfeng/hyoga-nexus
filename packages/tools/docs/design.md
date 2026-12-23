# 工具包设计

`nexus_tools` 负责工具注册、内置工具与授权网关。网关不授予权限：绑定、实时授权与审批是工具可用的唯一途径。工具调用加固见[正式规格](../../../openspec/specs/tool-call-hardening/spec.md)。

## 模块

| 模块 | 职责 |
| --- | --- |
| `registry` | `RegisteredTool`、`ToolRegistry`、调用适配 |
| `builtins` | 内置工具与编辑器目录（`catalog.py`，返回 `risk` 与派生的 `risk_level`） |
| `gateway` | `AuthorizedToolGateway`：执行管线、外置、截断、审批与放行接入 |
| `public` | `PublicGateway`：Native 主会话与子智能体统一的公开工具投影与参数说明 |
| `arguments` | 参数容错和旧参数别名归一：`repair_json`、`normalize_legacy_aliases`、`coerce`、`describe_errors` |
| `output` | 头尾截断 `truncate` |
| `threats` | 工具输出注入特征扫描 |
| `policy` | 风险 × 访问级别 → `allow` / `ask` / `deny` |
| `guard` | 参数守卫：随包 JSON 规则、去混淆匹配 |

## 端口

`ToolAccessPort` 必需 `authorize`、`start`、`finish`、`denied`；可选 `approval(call, reason, risk, rules)`、`grant(call)`、`observe(invocation_id, kind, payload)`、`spill`、`progress`。缺少可选方法时按「不支持」处理：不放行、不写事件，向严格一侧回退。

## 测试

`tests/test_tool_call_hardening.py`（参数容错、输出控制、循环检测、风险与访问级别、守卫）、`tests/test_tool_grants.py`（会话放行）、`tests/test_tool_output_spill.py`（外置）。

## 专题导航

- [工具与授权网关](design/gateway.md)
- [授权管线、风险分级与参数守卫](design/authorization.md)
- [工具分组、目录装配与渐进加载](design/catalog.md)
- [Native 工具、反馈与模型说明](design/native.md)
- [工具流水线](tool-pipelines.md)

## Native 公开工具选择

PublicGateway 为 Native 主会话与委派子智能体唯一的模型工具网关，在 Run 内复用规范化定义与最近一次投影，每轮重新检查候选授权，执行时再次校验底层操作。主会话 `selection_strategy` 默认 `dynamic`，按场景、技能依赖和点名选择；实验 `sticky` 延续上一轮仍获授权的工具；子智能体采用 `stable` 首轮直接提供已委派的全部公开工具。最后一轮统一撤下工具。
