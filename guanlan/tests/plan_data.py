"""隔离库测试中用单个 Selection 准备一批计划数据集。"""

from guanlan.collection.catalog import PRIMARY_PLAN, Selection
from guanlan.collection.plans import save_datasets


def configure(db, collection: Selection, *, enabled=False, requests_per_minute=None):
    """拆分测试样本的共同参数，使用正式的授权校验逻辑。"""
    items = {}
    for ds in collection.datasets:
        code = (
            "close" if collection.exchanges and ds != "行情快照" else PRIMARY_PLAN[ds]
        )
        data = collection.model_dump(exclude_unset=True)
        data["datasets"] = [ds]
        if "rules" in data:
            data["rules"] = {k: v for k, v in data["rules"].items() if k == ds}
        if "all_boards" in data:
            data["all_boards"] = [k for k in data["all_boards"] if k == ds]
        items.setdefault(code, {})[ds] = Selection.model_validate(data)
    for plan, selections in items.items():
        previous = {
            row["dataset"]: Selection.model_validate(row["settings"]["collection"])
            for row in db.execute(
                "SELECT dataset,settings FROM collection_dataset WHERE plan_code=%s",
                (plan,),
            )
        }
        save_datasets(db, plan, {**previous, **selections})
        if requests_per_minute:
            db.execute("""UPDATE collection_dataset SET settings=jsonb_set(settings,'{requests_per_minute}',to_jsonb(%s::int))
                        WHERE plan_code=%s AND dataset=ANY(%s)""",(requests_per_minute,plan,list(selections)))
        db.execute(
            "UPDATE collection_plan SET enabled=%s,managed=true WHERE code=%s",
            (enabled, plan),
        )


def stop_plan(db, code):
    """模拟测试中的计划停止。"""
    return db.execute(
        """UPDATE job SET state='cancelled',lease_until=NULL,finished_at=now()
        WHERE payload->>'plan_code'=%s AND state IN ('queued','running') RETURNING id""",
        (code,),
    ).fetchall()


def run_dataset(db, key, token, **kwargs):
    """按数据集键手动入队并使用默认的增量策略。"""
    from guanlan.collection.engine import enqueue

    return enqueue(db, key, token, "manual", operation="history", **kwargs)


def save_plan(client, path, selection, *, enabled=False):
    """通过计划 API 保存测试配置，按数据集复制共用参数。"""
    clock = next(p for p in client.get("plans").json() if p["code"] == path.split("/")[-1])
    items = {}
    for ds in selection["datasets"]:
        item = dict(selection, datasets=[ds])
        if "rules" in item:
            item["rules"] = {k: v for k, v in item["rules"].items() if k == ds}
        items[ds] = item
    return client.put(path, json={
        "revision": clock["revision"], "schedule_type": clock["schedule_type"],
        "config": clock["config"], "enabled": enabled, "datasets": items,
    })
