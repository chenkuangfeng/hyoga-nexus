# 验证记录

## 已执行

- `uv run --locked pytest tests/test_native_engine_golden.py -q`：7 passed。覆盖 `model.started` / `model.completed` 携带 `max_context_tokens`、轨迹 `request_snapshot.max_context_tokens` 与事件一致。
- `corepack pnpm --filter @nexus-web/workspace exec tsx --test src/utils/contextUsage.test.ts`：5 passed。覆盖实时事件、`model.completed` 回退、非法/缺失字段、百分比取整与阈值、重开会话的轨迹回退与压缩记录排除。

## 未执行

- 工作台与 core 的类型检查、i18n 全量审计、`pnpm build`、浏览器用例：当前环境内存受限，未运行。
- 真实服务下的界面联调：未运行。

## 已知边界

- 旧 Run 的事件和轨迹快照没有 `max_context_tokens`，这些会话不显示指示器，不回填猜测值。
- 百分比以完整窗口为分母，不减去输出预留；压缩阈值仍由 Runtime 计算。
