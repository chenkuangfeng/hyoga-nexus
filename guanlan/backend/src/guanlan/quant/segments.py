"""按 Qlib DatasetH 的训练、验证、测试段或扩展窗口生成无重叠样本。"""

import numpy as np

from ..selection.store import Gap


def splits(usable, dates, spec):
    """每段收益的退出日不得越过边界，预热只读历史。"""
    if spec.segments:
        parts = []
        for start, end in (
            spec.segments.train,
            spec.segments.valid,
            spec.segments.test,
        ):
            ids = np.array(
                [
                    i
                    for i in usable
                    if dates[i] >= start and dates[i + spec.horizon] <= end
                ],
                dtype=int,
            )
            if len(ids) < 2:
                raise Gap("分段超出历史范围或剔除跨段标签后样本不足")
            parts.append(ids)
        yield "valid", parts[0], parts[1]
        yield "test", np.concatenate(parts[:2]), parts[2]
        return
    for index, test in enumerate(
        np.array_split(usable[len(usable) * spec.train_pct // 100 :], spec.folds)
    ):
        train = usable[usable + spec.horizon < test[0]]
        if not len(train):
            raise Gap("隔离预测周期后无训练样本，请增加历史长度")
        yield f"fold {index + 1}", train, test
