"""技能选择准确率评估器（路线图 9.2）。

评估器只负责计分：输入固定样例集与「每条请求实际选了哪个技能」的结果，输出各项指标。
真实模型的结果由运行器产出（见 README）；离线基线 `lexical_select` 只用于验证评估器与样例集自洽。

命令行：
    python harness.py --baseline
    python harness.py --selections selections.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
CATEGORIES = ('direct', 'confusable', 'ambiguous', 'none')


def load_catalog(path: Path = HERE / 'catalog.json') -> list[dict]:
    """读取技能目录，每项含 `name` 与 `description`。"""
    return json.loads(path.read_text(encoding='utf-8'))


def load_cases(path: Path = HERE / 'cases.jsonl') -> list[dict]:
    """读取样例集；`expected` 为技能名，`null` 表示不应加载任何技能。"""
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def load_selections(path: Path) -> dict[str, str | None]:
    """读取选择结果，每行 `{id, selected}`；`selected` 为技能名或 `null`。"""
    return {row['id']: row['selected']
            for row in (json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip())}


def _empty() -> dict:
    return {'total': 0, 'correct': 0, 'wrong_pick': 0, 'miss': 0, 'false_trigger': 0}


def score(cases: list[dict], selections: dict[str, str | None], catalog: list[dict] | None = None) -> dict:
    """按样例对选择结果计分。

    Raises:
        ValueError: 结果缺少样例，或选择了目录之外的技能（不静默计分）。
    """
    names = {item['name'] for item in (catalog if catalog is not None else load_catalog())}
    missing = [case['id'] for case in cases if case['id'] not in selections]
    if missing:
        raise ValueError(f'selections missing cases: {missing}')
    buckets: dict[str, dict] = defaultdict(_empty)
    for case in cases:
        selected, expected = selections[case['id']], case['expected']
        if selected is not None and selected not in names:
            raise ValueError(f"case {case['id']} selected unknown skill {selected!r}")
        for bucket in (buckets[case['category']], buckets['all']):
            bucket['total'] += 1
            if selected == expected:
                bucket['correct'] += 1
            elif expected is None:
                bucket['false_trigger'] += 1
            elif selected is None:
                bucket['miss'] += 1
            else:
                bucket['wrong_pick'] += 1
    report = {}
    for key, bucket in buckets.items():
        total = bucket['total']
        report[key] = {**bucket, 'accuracy': bucket['correct'] / total}
    return report


def _grams(text: str) -> set[str]:
    """英文按词、中日韩按字符二元组切分。"""
    text = text.lower()
    grams = set(re.findall(r'[a-z0-9]{3,}', text))
    for run in re.findall(r'[\u3040-\u30ff\u4e00-\u9fff]+', text):
        grams.update(run[i:i + 2] for i in range(len(run) - 1))
    return grams


def lexical_select(request: str, catalog: list[dict], threshold: int = 2) -> str | None:
    """离线基线：与描述的词重叠最多者，达不到阈值则不选。仅用于自检，不代表真实模型。"""
    request_grams = _grams(request)
    best, best_score = None, 0
    for item in catalog:
        value = len(request_grams & _grams(item['name'].replace('-', ' ') + ' ' + item['description']))
        if value > best_score:
            best, best_score = item['name'], value
    return best if best_score >= threshold else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--baseline', action='store_true')
    source.add_argument('--selections', type=Path)
    args = parser.parse_args(argv)
    catalog, cases = load_catalog(), load_cases()
    selections = ({case['id']: lexical_select(case['request'], catalog) for case in cases}
                  if args.baseline else load_selections(args.selections))
    print(json.dumps(score(cases, selections, catalog), ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
