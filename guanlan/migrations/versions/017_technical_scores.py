"""技术评分独立版本、逐日结果与递推进度。"""

import sqlalchemy as sa
from alembic import op

revision = "017"
down_revision = "016"

# 固化首次发布参数，未来新增版本不得改变历史重放的输入。
INITIAL = """{
  "ma": [5, 10, 20, 60],
  "macd": [12, 26, 9],
  "kdj": [9, 3, 3],
  "rsi": 14,
  "rsi_flat": 50.0,
  "kdj_initial": 50.0,
  "kdj_flat": 50.0,
  "macd_multiplier": 2.0,
  "boll": [20, 2.0],
  "weights": {"ma": 25.0, "macd": 20.0, "vol": 20.0, "rsi": 15.0, "kdj": 10.0, "boll": 10.0},
  "min_days": 65,
  "ma_lags": [1, 5, 5],
  "ma_points": [3.0, 4.0, 4.0, 5.0, 2.0, 4.0, 3.0],
  "macd_points": [4.0, 3.0, 5.0, 3.0, 3.0, 2.0],
  "cross_days": 3,
  "macd_zero": 0.0,
  "volume_ma": [5, 10, 20],
  "volume_days": 5,
  "share_days": 5,
  "up_bounds": [1.0, 1.5, 3.0],
  "up_points": [5.0, 8.0, 10.0, 6.0],
  "flat_points": 4.0,
  "down_bounds": [0.8, 1.5],
  "down_points": [5.0, 2.0, 0.0],
  "volume_points": [2.0, 3.0],
  "share_bounds": [0.3, 0.4, 0.5, 0.6, 0.7],
  "share_points": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
  "rsi_bounds": [30.0, 35.0, 45.0, 50.0, 55.0, 70.0, 80.0],
  "rsi_points": [1.0, 3.0, 5.0, 8.0, 12.0, 15.0, 11.0, 6.0],
  "k_bounds": [20.0, 80.0],
  "kdj_points": [3.0, 2.0, 2.0, 1.0, 2.0],
  "boll_bounds": [0.0, 0.3, 0.5, 0.7, 1.1],
  "boll_upper": 1.0,
  "boll_points": [0.0, 2.0, 5.0, 8.0, 10.0, 7.0, 4.0],
  "boll_flat": 5.0,
  "bias": [0.08, 0.2],
  "surge_days": 5,
  "surge": 0.25,
  "stall_volume": 3.0,
  "stall_range": [0.0, 0.02],
  "drop_volume": 2.0,
  "drop": -0.05,
  "shadow": 0.6,
  "amplitude": 0.05,
  "divergence_days": 19,
  "risk_points": [4.0, 6.0, 5.0, 5.0, 8.0, 4.0, 5.0],
  "risk_cap": 20.0,
  "grades": [40.0, 50.0, 60.0, 70.0, 80.0, 90.0],
  "trend": [-15.0, -5.0, 5.0, 15.0]
}"""


def upgrade():
    """历史结果不绑定可移出的自选行，彻底清理时按代码删除。"""
    op.execute("""
    CREATE TABLE score_rule (
        version text PRIMARY KEY, config jsonb NOT NULL, active boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE UNIQUE INDEX score_one_active ON score_rule(active) WHERE active;
    CREATE TABLE technical_score (
        symbol text NOT NULL, day date NOT NULL, version text NOT NULL REFERENCES score_rule,
        total double precision CHECK(total BETWEEN 0 AND 100), result jsonb NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(symbol,version,day)
    );
    CREATE INDEX score_pool_day ON technical_score(version,day DESC,total DESC);
    CREATE TABLE score_progress (
        symbol text NOT NULL, version text NOT NULL REFERENCES score_rule, day date NOT NULL,
        state jsonb NOT NULL, checked_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(symbol,version)
    );
    """)
    op.get_bind().execute(
        sa.text(
            "INSERT INTO score_rule(version,config,active) VALUES ('v1',CAST(:rules AS jsonb),true)"
        ),
        {"rules": INITIAL},
    )


def downgrade():
    """回退只移除评分派生数据与配置。"""
    op.execute("DROP TABLE score_progress,technical_score,score_rule")
