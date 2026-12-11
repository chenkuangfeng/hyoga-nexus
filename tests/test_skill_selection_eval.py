"""技能选择评估集（evals/skills）的回归测试：样例集完整、计分正确、基线可运行。"""
import importlib.util
from pathlib import Path

import pytest

DIR = Path(__file__).resolve().parents[1] / 'evals' / 'skills'
spec = importlib.util.spec_from_file_location('skill_selection_harness', DIR / 'harness.py')
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)

CATALOG, CASES = harness.load_catalog(), harness.load_cases()


def test_case_set_is_complete_and_consistent():
    names = {item['name'] for item in CATALOG}
    assert len({case['id'] for case in CASES}) == len(CASES)
    assert {case['category'] for case in CASES} == set(harness.CATEGORIES)
    assert all(case['expected'] is None or case['expected'] in names for case in CASES)
    assert {case['expected'] for case in CASES if case['expected']} <= names
    assert any(case['expected'] is None for case in CASES)


def test_perfect_selection_scores_one():
    report = harness.score(CASES, {case['id']: case['expected'] for case in CASES}, CATALOG)
    assert report['all']['accuracy'] == 1.0
    assert all(report[key]['correct'] == report[key]['total'] for key in report)


def test_error_kinds_are_counted_separately():
    selections = {case['id']: case['expected'] for case in CASES}
    wrong = next(case for case in CASES if case['expected'] == 'csv-profile')
    miss = next(case for case in CASES if case['expected'] == 'weekly-report')
    trigger = next(case for case in CASES if case['expected'] is None)
    selections[wrong['id']] = 'csv-to-chart'
    selections[miss['id']] = None
    selections[trigger['id']] = 'demo-ping'
    total = harness.score(CASES, selections, CATALOG)['all']
    assert (total['wrong_pick'], total['miss'], total['false_trigger']) == (1, 1, 1)
    assert total['correct'] == total['total'] - 3


def test_missing_or_unknown_selection_is_rejected():
    full = {case['id']: case['expected'] for case in CASES}
    with pytest.raises(ValueError, match='missing'):
        harness.score(CASES, {k: v for k, v in full.items() if k != CASES[0]['id']}, CATALOG)
    with pytest.raises(ValueError, match='unknown skill'):
        harness.score(CASES, {**full, CASES[0]['id']: 'no-such-skill'}, CATALOG)


def test_lexical_baseline_runs_and_beats_chance():
    selections = {case['id']: harness.lexical_select(case['request'], CATALOG) for case in CASES}
    report = harness.score(CASES, selections, CATALOG)
    assert report['all']['accuracy'] >= 0.5
