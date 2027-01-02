"""将旧授权拆为计划数据集，删除独立的分组时钟。"""

import json

from alembic import op
import sqlalchemy as sa

revision = "061"
down_revision = "060"

# 固定升级时的目录，后续调整业务计划不能改变已发布迁移的结果。
_DESTINATIONS = {
    "boards": {
        "中证指数估值": "close",
        "中证调样公告": "base",
        "同花顺个股概念": "base",
        "同花顺个股行业": "base",
        "同花顺概念成员": "base",
        "同花顺概念日线": "close",
        "同花顺行业成员": "base",
        "同花顺行业日线": "close",
        "指数PB": "close",
        "指数成分权重": "base",
    },
    "cross": {"AH配对比价": "other", "转债价值序列": "other", "转债正股比价": "other"},
    "events": {
        "IPO审核进度": "finance",
        "事件索引": "finance",
        "公司行动": "finance",
        "回购": "finance",
        "文件": "finance",
        "研报预测": "finance",
        "股东增减持": "finance",
        "股东户数": "finance",
        "股东机构": "finance",
        "股份解禁": "finance",
        "股份质押": "finance",
        "调研": "finance",
        "风险事件": "finance",
    },
    "flows": {
        "两融": "capital",
        "全市场资金流": "capital",
        "六类池": "capital",
        "北交所两融明细": "capital",
        "北交所两融汇总": "capital",
        "北向历史汇总": "capital",
        "南向持股": "capital",
        "南向汇总": "capital",
        "同花顺概念资金首页": "capital",
        "同花顺行业资金首页": "capital",
        "大宗交易": "capital",
        "席位": "capital",
        "沽空": "capital",
        "筹码分布": "close",
        "资金分档": "capital",
        "龙虎榜": "capital",
    },
    "funds": {
        "互联互通机构统计": "other",
        "基金股票组合": "other",
        "基金行业配置": "other",
        "沪市ETF份额": "other",
        "深市ETF份额": "other",
    },
    "macro": {
        "M2同比": "other",
        "PPI同比": "other",
        "出口同比": "other",
        "利率曲线": "other",
        "宏观发布": "other",
        "工业增加值同比": "other",
        "汇率": "other",
        "社融": "other",
        "非制造业PMI": "other",
    },
    "media": {
        "个股投票": "capital",
        "个股新闻": "finance",
        "机构参与度": "capital",
        "沪市互动问答": "finance",
        "深市互动问答": "finance",
    },
    "prices": {
        "分钟": "live",
        "复权因子": "close",
        "技术指标": "close",
        "指数": "close",
        "日线": "close",
        "港股分钟": "live",
    },
    "quotes": {"行情快照": "live"},
    "realtime": {
        "交易时段状态": "live",
        "分时成交明细": "live",
        "分钟": "live",
        "市场汇总": "live",
        "港股人气榜": "live",
        "热榜": "live",
        "盘前分钟": "live",
        "盘口快照": "live",
        "盘口档位": "live",
        "行情快照": "live",
        "逐笔成交": "live",
        "集合竞价": "live",
    },
    "reference": {
        "互联互通资格": "base",
        "交易状态": "close",
        "交易规则": "base",
        "交易费用": "base",
        "代码沿革": "base",
        "北交所两融标的": "base",
        "历史成分": "base",
        "同花顺板块目录": "base",
        "成分变更": "base",
        "日历": "base",
        "股本": "base",
        "证券": "base",
    },
    "reports": {
        "估值": "close",
        "分部经营": "finance",
        "利润表": "finance",
        "商誉减值专题": "finance",
        "商誉减值预期专题": "finance",
        "指数估值": "close",
        "指标": "finance",
        "港股盈利预测": "finance",
        "现金流量表": "finance",
        "财报原项": "finance",
        "财报头": "finance",
        "资产负债表": "finance",
        "预告快报": "finance",
    },
    "universe": {
        "交易状态": "close",
        "估值": "close",
        "复权因子": "close",
        "指标": "close",
        "日线": "close",
        "股本": "close",
        "资金分档": "close",
    },
}


def upgrade() -> None:
    """在同一事务内转换。必须先停止写入并等待所有采集任务结束。"""
    db = op.get_bind()
    op.execute(
        "LOCK TABLE collection_plan, schedule_task, job IN ACCESS EXCLUSIVE MODE"
    )
    if db.scalar(
        sa.text(
            "SELECT EXISTS(SELECT FROM job WHERE kind='collection' AND state IN ('queued','running'))"
        )
    ):
        raise RuntimeError("请先停止调度并等待采集任务结束，再升级计划配置")
    op.execute("""
        CREATE TABLE collection_dataset (
            plan_code text NOT NULL REFERENCES collection_plan(code),
            dataset text NOT NULL,
            code text GENERATED ALWAYS AS (plan_code || '/' || dataset) STORED PRIMARY KEY,
            settings jsonb NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(plan_code,dataset),
            CHECK ((settings #> '{collection,datasets}' = jsonb_build_array(dataset)) IS TRUE)
        );
        DROP INDEX collection_active;
        ALTER TABLE job DROP CONSTRAINT job_schedule_code_fkey;
        ALTER TABLE job RENAME COLUMN schedule_code TO dataset_key;
        ALTER INDEX job_schedule_idx RENAME TO job_dataset_idx;
        UPDATE job SET dataset_key = (payload->>'plan_code') || '/' ||
            coalesce(payload->>'unit_dataset',payload #>> '{selection,datasets,0}')
            WHERE dataset_key IS NOT NULL;
        CREATE UNIQUE INDEX collection_active ON job(dataset_key)
            WHERE kind='collection' AND state IN ('queued','running');
    """)
    rows = db.execute(
        sa.text("""
        SELECT code,schedule_config FROM schedule_task
        WHERE schedule_config ? 'collection'
        ORDER BY CASE WHEN code IN ('quotes','universe') THEN 0
                      WHEN code='realtime' THEN 1 ELSE 2 END, code
    """)
    ).mappings()
    for row in rows:
        cfg = row["schedule_config"]
        saved = cfg.get("collection") or {}
        for ds in saved.get("datasets", []):
            plan = _DESTINATIONS[row["code"]][ds]
            item = {**saved, "datasets": [ds]}
            if "rules" in saved:
                item["rules"] = {d: r for d, r in saved["rules"].items() if d == ds}
            if "all_boards" in saved:
                item["all_boards"] = [d for d in saved["all_boards"] if d == ds]
            settings = {
                "collection": item,
                "requests_per_minute": cfg.get("requests_per_minute", 60),
            }
            db.execute(
                sa.text("""
                INSERT INTO collection_dataset(plan_code,dataset,settings)
                VALUES (:plan,:ds,CAST(:settings AS jsonb))
                ON CONFLICT (plan_code,dataset) DO NOTHING
            """),
                dict(plan=plan, ds=ds, settings=json.dumps(settings)),
            )
    op.execute("""
        UPDATE collection_plan p SET managed=true WHERE NOT managed AND
            EXISTS (SELECT FROM collection_dataset d WHERE d.plan_code=p.code);
        DROP TABLE schedule_task;
        DROP TABLE retired_schedule;
    """)


def downgrade() -> None:
    """仅支持尚未配置或执行的空库回退。已有授权无法无损合并。"""
    db = op.get_bind()
    if db.scalar(
        sa.text(
            "SELECT EXISTS(SELECT FROM collection_dataset) OR EXISTS(SELECT FROM job WHERE dataset_key IS NOT NULL)"
        )
    ):
        raise RuntimeError("请用升级前的数据库备份恢复")
    op.execute("""
        DROP TABLE collection_dataset;
        DROP INDEX collection_active;
        ALTER TABLE job RENAME COLUMN dataset_key TO schedule_code;
        ALTER INDEX job_dataset_idx RENAME TO job_schedule_idx;
        CREATE TABLE schedule_task (
          code text PRIMARY KEY, name text NOT NULL, description text NOT NULL DEFAULT '',
          kind text NOT NULL CHECK(kind IN ('preview','daily','collection')),
          network boolean NOT NULL DEFAULT false, enabled boolean NOT NULL DEFAULT false,
          schedule_type text NOT NULL CHECK(schedule_type IN ('daily','interval','cron')),
          schedule_config jsonb NOT NULL, timezone text NOT NULL DEFAULT 'Asia/Shanghai',
          next_run_at timestamptz, last_run_at timestamptz, updated_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE job ADD FOREIGN KEY(schedule_code) REFERENCES schedule_task(code);
        CREATE UNIQUE INDEX collection_active ON job(schedule_code,coalesce(payload->>'unit_dataset',''))
          WHERE kind='collection' AND state IN ('queued','running');
    """)
    for code, name, description, kind, network, timing, config in [
        (
            "reference",
            "基础与市场",
            "按数据集和市场独立配置，默认关闭。",
            "collection",
            True,
            "daily",
            {"time": "18:30", "weekdays_only": False},
        ),
        (
            "flows",
            "资金与榜单",
            "按数据集和市场独立配置，默认关闭。",
            "collection",
            True,
            "daily",
            {"time": "18:30", "weekdays_only": False},
        ),
        (
            "reports",
            "财务与估值",
            "按数据集和市场独立配置，默认关闭。",
            "collection",
            True,
            "daily",
            {"time": "18:30", "weekdays_only": False},
        ),
        (
            "events",
            "股东与事件",
            "按数据集和市场独立配置，默认关闭。",
            "collection",
            True,
            "daily",
            {"time": "18:30", "weekdays_only": False},
        ),
        (
            "prices",
            "行情与交易",
            "日线、指数、复权因子与分钟线等盘后量价采集。",
            "collection",
            True,
            "daily",
            {"time": "18:30", "weekdays_only": False},
        ),
        (
            "realtime",
            "实时与盘中",
            "行情快照、分钟线、热榜与市场汇总等实时数据。",
            "collection",
            True,
            "interval",
            {"unit": "minutes", "every": 15, "requests_per_minute": 60},
        ),
        (
            "macro",
            "宏观与汇率",
            "利率曲线、宏观经济指标发布与汇率。",
            "collection",
            True,
            "daily",
            {"time": "18:30", "weekdays_only": False},
        ),
        (
            "boards",
            "板块与指数",
            "板块行情、成员、资金、估值和中证调样公告。",
            "collection",
            True,
            "daily",
            {"time": "19:30", "weekdays_only": True, "requests_per_minute": 30},
        ),
        (
            "media",
            "新闻与互动",
            "自选股新闻、交易所互动问答、投票与机构参与度。",
            "collection",
            True,
            "daily",
            {"time": "19:30", "weekdays_only": True, "requests_per_minute": 30},
        ),
        (
            "funds",
            "基金与机构",
            "沪深 ETF 份额、基金持仓、行业配置与互联互通机构统计。",
            "collection",
            True,
            "daily",
            {"time": "19:30", "weekdays_only": True, "requests_per_minute": 30},
        ),
        (
            "cross",
            "跨市场与衍生品",
            "AH 股比价、转债正股比价及价值序列。",
            "collection",
            True,
            "daily",
            {"time": "19:30", "weekdays_only": True, "requests_per_minute": 30},
        ),
        (
            "universe",
            "全市场行情",
            "沪深京共享日线与复权因子，历史初始化需手动触发。",
            "collection",
            True,
            "daily",
            {"time": "18:30", "weekdays_only": True, "requests_per_minute": 30},
        ),
        (
            "quotes",
            "全市场快照",
            "按沪深京名录批量更新最新行情，定时仅在已确认的交易时段执行。",
            "collection",
            True,
            "cron",
            {"expression": "*/5 9-11,13-15 * * 1-5", "requests_per_minute": 60},
        ),
    ]:
        db.execute(
            sa.text("""INSERT INTO schedule_task
            (code,name,description,kind,network,schedule_type,schedule_config,enabled,timezone,updated_at)
            VALUES(:code,:name,:description,:kind,:network,:timing,CAST(:config AS jsonb),false,'Asia/Shanghai',now())"""),
            dict(
                code=code,
                name=name,
                description=description,
                kind=kind,
                network=network,
                timing=timing,
                config=json.dumps(config),
            ),
        )
    op.execute(
        "CREATE TABLE retired_schedule AS SELECT * FROM schedule_task WITH NO DATA"
    )
    for code, name, description, kind, network, timing, config in [
        (
            "plan_preview",
            "采集范围预览",
            "离线核对本任务的证券和回溯范围，生成采集计划预览，不触发外部联网请求。",
            "preview",
            False,
            "daily",
            {"time": "00:00", "weekdays_only": False},
        ),
        (
            "daily_sync",
            "日线同步",
            "联网拉取本任务范围内沪深京港股票的不复权日线，默认关闭自动调度，需用户显式开启。",
            "daily",
            True,
            "daily",
            {"time": "18:00", "weekdays_only": False},
        ),
    ]:
        db.execute(
            sa.text("""INSERT INTO retired_schedule
            (code,name,description,kind,network,schedule_type,schedule_config,enabled,timezone,updated_at)
            VALUES(:code,:name,:description,:kind,:network,:timing,CAST(:config AS jsonb),false,'Asia/Shanghai',now())"""),
            dict(
                code=code,
                name=name,
                description=description,
                kind=kind,
                network=network,
                timing=timing,
                config=json.dumps(config),
            ),
        )
