# 设计

- `catalog.json`：技能 `name` 与 `description`，描述风格与真实技能索引一致。
- `cases.jsonl`：每行 `{id, category, request, expected}`；类别为 `direct`（明确需求）、`confusable`（有干扰技能）、`ambiguous`（表述模糊）、`none`（无需技能）。
- `harness.py`：`load_cases`、`score(cases, selections)`、基线 `lexical_select`（词与中日韩字符二元组重叠，仅作评估器自检）、命令行 `--baseline` 或 `--selections <jsonl>`（每行 `{id, selected}`）。
- 真实评估流程：用同一目录配置智能体，对每条请求运行一个 Run，取首个 `load_skill` / `run_skill` 的技能名写入结果文件，再交评估器计分。
