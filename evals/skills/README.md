# 技能选择评估

固定技能目录（`catalog.json`，含名称相近的干扰项）与请求样例（`cases.jsonl`），度量模型是否在该用技能时选对、不该用时不触发。

| 指标 | 含义 |
| --- | --- |
| 选对率 `accuracy` | 选择与期望一致（含期望「都不选」） |
| 误选 `wrong_pick` | 期望某技能，却选了另一个 |
| 漏选 `miss` | 期望某技能，却未选 |
| 误触发 `false_trigger` | 期望不选，却选了技能 |

按 `direct`、`confusable`、`ambiguous`、`none` 四类与总体分别统计。

## 运行

```bash
uv run python evals/skills/harness.py --baseline                 # 离线词重叠基线，仅验证评估器与样例自洽
uv run python evals/skills/harness.py --selections result.jsonl  # 对真实结果计分
```

`result.jsonl` 每行 `{"id": "d01", "selected": "weekly-report"}`，`selected` 为 `null` 表示未选技能。结果缺少样例或引用目录外技能时直接报错。

## 获取真实结果

用与 `catalog.json` 相同的技能目录配置智能体，对每条请求各运行一次，取首个 `load_skill` / `run_skill` 的技能名写入结果文件。真实模型准确率随路线图 3.2 的供应商验收补测；离线基线的数字不代表模型质量。

`tests/test_skill_selection_eval.py` 保证样例集完整、计分正确、基线可运行。检索引用正确率见 [知识库评估](../knowledge/README.md)。
