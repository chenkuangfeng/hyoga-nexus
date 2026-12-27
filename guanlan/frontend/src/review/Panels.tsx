import { Relations, Compare } from "./Relations";
import { useState } from "react";
import {
  Button,
  Card,
  Col,
  Flex,
  Input,
  Row,
  Select,
  Space,
  Tag,
  Typography,
  theme,
} from "antd";
import {
  Grid,
  Hint,
  show,
  type Report,
  type Heat,
  type Rule,
  type Point,
} from "./shared";

function Curve({ history }: { history: Point[] }) {
  const { token } = theme.useToken();
  const n = history.length;
  return (
    <svg
      role="img"
      aria-label="最近六十个交易日情绪温度，缺失和版本切换处断开"
      viewBox="0 0 620 130"
      width="100%"
      style={{ maxHeight: 210 }}
    >
      {[0, 20, 40, 60, 80, 100].map((x) => (
        <g key={x}>
          <text x={0} y={110 - x} fill={token.colorTextSecondary} fontSize={10}>
            {x}
          </text>
          <path
            d={"M24 " + (107 - x) + " H615"}
            stroke={token.colorBorderSecondary}
          />
        </g>
      ))}
      {history.map((p, i) => {
        if (p.score == null) return null;
        const step = 580 / Math.max(1, n - 1),
          x = 28 + i * step,
          y = 107 - p.score,
          prior = history[i - 1];
        return (
          <g key={p.day}>
            {prior?.score != null && prior.version === p.version && (
              <line
                x1={x - step}
                y1={107 - prior.score}
                x2={x}
                y2={y}
                stroke={token.colorPrimary}
                strokeWidth={2}
              />
            )}
            <circle cx={x} cy={y} r={2.4} fill={token.colorPrimary}>
              <title>
                {p.day} · {p.score} · {p.stage}
              </title>
            </circle>
          </g>
        );
      })}
      <text x={26} y={125} fill={token.colorTextSecondary} fontSize={11}>
        {history[0]?.day}
      </text>
      <text
        x={610}
        textAnchor="end"
        y={125}
        fill={token.colorTextSecondary}
        fontSize={11}
      >
        {history[n - 1]?.day}
      </text>
    </svg>
  );
}

/** 十项内容取自相同复盘版本，点击跳到明细。 */
export function Overview({
  r,
  jump,
}: {
  r: Report;
  jump: (key: string) => void;
}) {
  const p = r.cycle.history.at(-1)!;
  const entries = [
    [
      "市场强弱",
      "情绪",
      p.raw["广度"] == null ? "待补" : "上涨占比 " + show(p.raw["广度"], "%"),
    ],
    [
      "情绪阶段",
      "情绪",
      p.stage === "不确定"
        ? "证据不足"
        : p.stage + " · 持续 " + p.duration + " 日",
    ],
    [
      "题材演化",
      "热点",
      r.themes.filter((t) => t.rank === 1).map((t) => t.name + " · " + t.stage),
    ],
    ["焦点股", "热点", r.stocks.filter((t) => t.rank === 1).map((t) => t.key)],
    ["异动证据", "热点", r.evidence.map((t) => t.title)],
    ["活跃席位", "席位", r.seats.map((s) => s.name)],
    ["关注变化", "关注", r.alerts.map((a) => a.symbol)],
    ["风险", "情绪", r.risks.map((a) => a.name)],
    ["已知催化", "日历", r.calendar.map((a) => a.label)],
    ["相似案例", "情绪", r.cycle.similar.map((a) => a.day)],
  ] as const;
  return (
    <Row gutter={[16, 16]}>
      <Col xs={24} xl={11}>
        <Card title="情绪温度" extra={<Tag>{show(p.score)} / 100</Tag>}>
          {p.score != null ? (
            <Curve history={r.cycle.history} />
          ) : (
            <Hint type="secondary">
              至少需要 20 个可比历史值及三个有效分项。当前不发布温度。
            </Hint>
          )}
          <p>支持项　{show(p.evidence)}</p>
          <p>反向项　{show(p.counter)}</p>
          <Hint type="secondary">
            有效分项　{p.version || "待补"}。跨版本曲线断开。
          </Hint>
        </Card>
      </Col>
      <Col xs={24} xl={13}>
        <Card title="十项复盘">
          {entries.map(([title, target, values]) => (
            <Flex key={title} align="center" gap="small">
              <Button type="link" onClick={() => jump(target)}>
                {title}
              </Button>
              <Typography.Text ellipsis={{ tooltip: true }}>
                {typeof values === "string"
                  ? values
                  : values.slice(0, 4).join("、") || "暂无可见记录"}
              </Typography.Text>
            </Flex>
          ))}
        </Card>
      </Col>
    </Row>
  );
}

export function Emotion({ r }: { r: Report }) {
  return (
    <Flex vertical gap="middle">
      <Card title="广度与风险偏好">
        <Grid
          rows={[r.summary]}
          fields={{
            up: "上涨",
            flat: "平盘",
            down: "下跌",
            amount: "成交额",
            median: "涨幅中位数%",
            above5: "涨超 5% 家数",
            below5: "跌超 5% 家数",
            volatility: "截面波动%",
            turnover: "换手中位%",
            high_turnover: "换手 ≥20% 家数",
          }}
        />
        <Grid
          rows={r.trend}
          fields={{
            window: "窗口",
            samples: "连续样本",
            above: "站上均线%",
            high: "新高",
            low: "新低",
          }}
        />
        <Grid
          rows={r.preferences || []}
          fields={{
            group: "分层样本",
            count: "覆盖",
            valid: "有效",
            average: "平均涨跌%",
            volatility: "波动%",
            turnover: "换手%",
            amount: "成交额",
          }}
        />
        <Grid
          rows={r.ladder || []}
          fields={{
            level: "昨日板数",
            advanced: "晋级",
            valid: "有效",
            rate: "晋级率%",
            mean20: "此前 20 日均值%",
            days: "可比天数",
          }}
        />
        <Grid
          rows={r.money || []}
          fields={{
            group: "资金分组",
            samples: "样本",
            amount: "金额",
            share: "占总成交%",
          }}
        />
        <Grid rows={r.risks} fields={{ name: "负反馈", symbols: "证券" }} />
      </Card>
      <Card title="历史分位与周期">
        <Curve history={r.cycle.history} />
        <Hint>
          分项权重　
          {Object.entries(r.cycle.weights)
            .map(([k, v]) => k + " " + v)
            .join(" · ")}
        </Hint>
        <Grid
          rows={[...r.cycle.history].reverse()}
          fields={{
            day: "交易日",
            score: "温度",
            short: "短线",
            risk: "风险",
            slope: "斜率",
            previous: "前阶段",
            stage: "阶段",
            duration: "持续日",
            version: "可比分项",
          }}
          expand={(row) => (
            <Grid
              rows={Object.entries(row.raw).map(([key, value]) => ({
                key,
                value,
                rank: row.parts[key],
              }))}
              fields={{ key: "分项", value: "原值", rank: "分位" }}
            />
          )}
        />
        <Grid
          rows={r.cycle.comparison}
          fields={{
            window: "此前交易日",
            amount: "平均成交额",
            change: "成交变化%",
            score: "平均温度",
          }}
        />
        <Grid
          rows={r.cycle.similar}
          fields={{ day: "相似日", stage: "阶段", distance: "分项距离" }}
        />
      </Card>
      <Card title="昨日固定组 · 盈亏效应">
        <Grid
          rows={r.effects}
          fields={{
            name: "组别",
            expected: "昨日",
            samples: "有效",
            opening: "平均开盘%",
            high_open: "高开率%",
            close: "平均收盘%",
            median: "中位数%",
            positive: "正收益率%",
            adverse: "最大不利%",
            sealed: "再板",
            limit_down: "跌停",
          }}
          expand={(row) => show(row.symbols)}
        />
      </Card>
      <Card title="开盘前竞价">
        <Grid
          rows={r.auctions}
          fields={{
            day: "日期",
            symbol: "证券",
            auction_at: "时刻",
            indicative_price: "参考价",
            matched: "匹配量",
            unmatched: "未匹配量",
            side: "方向",
            provider: "来源",
          }}
        />
      </Card>
    </Flex>
  );
}

function Evidence({ r, symbol }: { r: Report; symbol?: string }) {
  return (
    <Grid
      rows={r.evidence.filter((x) => !symbol || x.symbol === symbol)}
      fields={{
        day: "日期",
        symbol: "证券",
        category: "类别",
        title: "内容",
        opposite: "反证或风险",
      }}
      action={(row) => (
        <Space wrap>
          {row.sources.map((s, i) =>
            s.url && /^https?:\/\//i.test(s.url) ? (
              <a key={i} href={s.url} target="_blank" rel="noreferrer">
                {s.provider}
              </a>
            ) : (
              <Tag key={i}>{s.provider}</Tag>
            ),
          )}
        </Space>
      )}
    />
  );
}

export function Radar({ r }: { r: Report }) {
  const [search, setSearch] = useState("");
  const [span, setSpan] = useState(5);
  const match = (x: Heat) =>
    [x.key, x.name, ...(x.themes || []), ...(x.members || [])]
      .join(" ")
      .includes(search);
  const details = (item: Heat) => (
    <Flex vertical gap="small">
      <Hint>
        可比版本　{item.version}
        。排名只在相同版本内有效，热度与角色均为候选解释。
      </Hint>
      <Grid
        rows={Object.entries(item.raw).map(([key, value]) => ({
          key,
          value,
          rank: item.parts[key],
        }))}
        fields={{ key: "分项", value: "原值", rank: "同期百分位" }}
      />
      <Grid
        rows={item.history.slice(-span)}
        fields={{
          day: "日期",
          score: "分数",
          rank: "排名",
          stage: "阶段",
          roles: "角色",
          version: "版本",
        }}
      />
      {item.members ? (
        <Hint>可见成分　{show(item.members)}</Hint>
      ) : (
        <>
          <Grid
            rows={r.seats.filter((row) => row.symbol === item.key)}
            fields={{
              name: "席位",
              window: "窗口",
              net: "净额",
              reasons: "上榜原因",
            }}
          />
          <Grid
            rows={item.facts || []}
            fields={{
              pool: "榜单",
              industry: "行业",
              first: "首次封板",
              last: "末次封板",
              break_count: "炸板次数",
              seal: "封单金额",
              provider: "来源",
            }}
          />
          <Evidence r={r} symbol={item.key} />
        </>
      )}
    </Flex>
  );
  return (
    <Flex vertical gap="middle">
      <Flex wrap gap="small">
        <Input.Search
          allowClear
          placeholder="题材、证券或成分"
          style={{ maxWidth: 300 }}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Select
          aria-label="历史观察窗口"
          value={span}
          options={[1, 3, 5, 10, 20].map((value) => ({
            value,
            label: value + " 日",
          }))}
          onChange={setSpan}
        />
      </Flex>
      <Hint type="secondary">
        题材公开榜为 A
        股范围，成分和席位按所选市场统计。展开查看各项来源和同期分位。
      </Hint>
      <Card title="热点雷达">
        <Grid
          rows={r.themes.filter(match)}
          fields={{
            name: "题材",
            stage: "周期",
            duration: "持续日",
            score: "热度",
            rank: "版内排名",
            delta: "变化",
            "raw.价格": "涨幅%",
            "raw.广度": "上涨占比%",
            "raw.成交": "成交额",
            "raw.席位": "净额",
            version: "版本",
          }}
          expand={details}
        />
      </Card>
      <Card title="个股热点与逻辑">
        <Grid
          rows={r.stocks.filter(match)}
          fields={{
            key: "证券",
            score: "热度",
            rank: "版内排名",
            roles: "角色候选",
            theme_names: "关联题材",
            level: "板数",
            "raw.价格": "涨幅%",
            "raw.速度": "变化速度",
            "raw.成交": "成交额",
            "raw.席位": "净额",
            version: "版本",
          }}
          expand={details}
        />
      </Card>
      <Card title="异动证据与澄清">
        <Hint>公开信息及同时发生的交易事实不能证明因果关系。</Hint>
        <Evidence r={r} />
      </Card>
    </Flex>
  );
}

export function Seats({
  r,
  save,
}: {
  r: Report;
  save: (record: Rule) => void;
}) {
  const [word, setWord] = useState("");
  const match = (v: object) => JSON.stringify(v).includes(word);
  if (r.spec.market === "HK")
    return <Hint>港股不适用 A 股龙虎榜和席位分析。</Hint>;
  return (
    <Flex vertical gap="middle">
      <Input.Search
        allowClear
        placeholder="证券、席位代码、营业部、原因或题材"
        onChange={(e) => setWord(e.target.value)}
      />
      <Card title="龙虎榜披露">
        <Grid
          rows={r.events.filter(match)}
          fields={{
            security_id: "证券",
            reason: "原因",
            start_date: "起日",
            end_date: "止日",
            net: "披露净额",
            amount: "成交额",
            provider: "来源",
          }}
        />
      </Card>
      <Card title="买卖动向">
        <Hint>
          区间榜独立列示。匿名席位不做身份关联，冲突明细不汇总。展开核实原榜两侧排名。
        </Hint>
        <Grid
          rows={r.seats.filter(match)}
          fields={{
            symbol: "证券",
            name: "营业部",
            tag: "研究标签",
            code: "席位代码",
            window: "窗口",
            direction: "方向",
            buy: "买入",
            sell: "卖出",
            net: "净额",
            share: "买入占成交%",
            conflict: "冲突",
            watched: "关注",
            previous_count: "此前同股次数",
          }}
          expand={(s) => (
            <Grid
              rows={s.details}
              fields={{
                event_id: "披露",
                side: "方向",
                rank: "名次",
                buy: "买入",
                sell: "卖出",
                provider: "来源",
              }}
            />
          )}
          action={(s) =>
            s.code ? (
              <Button
                onClick={() =>
                  save({ kind: "watch", label: s.code!, text: s.name })
                }
              >
                关注
              </Button>
            ) : (
              "匿名"
            )
          }
        />
      </Card>
      <Card title="席位档案与风格">
        <Compare r={r} />
        <Hint>
          展开查看买榜偏好、近 20 日与此前 120 日的差异及多日资金记录。少于 20
          个有效样本不排名。
        </Hint>
        <Grid
          rows={r.profiles.filter(match)}
          fields={{
            code: "席位",
            name: "营业部",
            tag: "研究标签",
            days: "活跃日",
            count: "次数",
            buy: "买入",
            sell: "卖出",
            net: "净额",
            mean: "平均",
            median: "中位",
            max: "最大",
          }}
          expand={(p) => (
            <>
              <Grid
                rows={p.styles}
                fields={{
                  name: "风格",
                  hits: "命中",
                  samples: "有效样本",
                  value: "指标%",
                  rank: "同期百分位",
                }}
              />
              <Grid
                rows={p.drift}
                fields={{
                  name: "风格变化",
                  samples: "近期样本",
                  prior_samples: "此前样本",
                  value: "近期%",
                  previous: "此前%",
                  delta: "变化%",
                }}
              />
              <Hint>
                历史净买披露后表现，仅含截至复盘日已到期且本地有连续行情的样本。
              </Hint>
              <Grid
                rows={p.performance || []}
                fields={{
                  period: "T +",
                  eligible: "到期",
                  samples: "有效",
                  mean: "平均收益%",
                  median: "中位收益%",
                  positive: "正收益率%",
                }}
              />
              <Grid
                rows={p.history}
                fields={{
                  day: "日期",
                  symbol: "证券",
                  buy: "买入",
                  sell: "卖出",
                  net: "净额",
                  themes: "题材",
                }}
              />
            </>
          )}
        />
      </Card>
      <Card title="席位共现">
        <Relations r={r} />
        <Grid
          rows={r.graph.filter(match)}
          fields={{
            a: "席位 A",
            b: "席位 B",
            count: "共同披露",
            jaccard: "交并比%",
            conditional: "P(B|A)%",
            lift: "提升度",
          }}
          expand={(p) => (
            <Grid
              rows={p.events}
              fields={{ day: "日期", symbol: "证券", direction: "方向" }}
            />
          )}
        />
      </Card>
      <Card title="题材轮动">
        <Hint>多题材净额等分，前后各五日的披露差异不代表实际资金路径。</Hint>
        <Grid
          rows={r.rotation}
          fields={{
            name: "题材",
            previous: "前五日",
            current: "近五日",
            change: "变化",
          }}
        />
      </Card>
    </Flex>
  );
}
