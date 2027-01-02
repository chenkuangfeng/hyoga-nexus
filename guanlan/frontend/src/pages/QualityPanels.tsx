import { datasetLabel } from "../collection";
import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Empty,
  Progress,
  Segmented,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  Popconfirm,
} from "antd";
import {
  CheckCircleOutlined,
  DatabaseOutlined,
  WarningOutlined,
  CalendarOutlined,
  ArrowRightOutlined,
} from "@ant-design/icons";
import { useMutation } from "@tanstack/react-query";
import { request } from "../api";
import "./quality.css";

export type Checks = Record<string, [number, number, number, number]>;
export interface CheckRow {
  metrics: Checks;
  points: Record<string, string | null>;
  unknown: number;
  missing: string[];
}
export interface Inspection extends CheckRow {
  matrix: { day: string; status: string; fields?: Record<string, string> }[];
}
export interface Quality {
  sectors: string[];
  configured: boolean;
  running: boolean;
  lo: string;
  hi: string;
  updated?: string;
  checked: number;
  timely: number[];
  total: number;
  bad: number;
  unknown: number;
  fields: Checks;
  risk: {
    symbol: string;
    name: string;
    issues: string[];
    score: number | null;
    uncertain: boolean;
  }[];
  timeline: { day: string; expected: number; daily: number; amount: number }[];
  tasks: { id: number; code: string; state: string; progress: number }[];
  history: {
    day: string;
    metrics: { sizes: Record<string, number>; fields: Checks };
  }[];
}
export const groups: Record<string, string> = {
  universe: "全市场行情",
  quotes: "全市场快照",
  realtime: "实时与盘中",
  reference: "基础与市场",
  prices: "行情与交易",
  flows: "资金与榜单",
  reports: "财务报告",
  events: "事件",
  macro: "宏观",
};
export const bytes = (n: number) =>
  n >= 1073741824
    ? (n / 1073741824).toFixed(2) + " GB"
    : n >= 1048576
      ? (n / 1048576).toFixed(1) + " MB"
      : Math.ceil(n / 1024) + " KB";
export const percent = (v?: number[]) =>
  v?.[1] ? Math.floor((1000 * v[0]) / v[1]) / 10 : null;
const pct = (v?: number[]) => (percent(v) == null ? "—" : percent(v) + "%");
const sections = {
  行情: [
    "日线",
    "开盘",
    "最高",
    "最低",
    "收盘",
    "成交量",
    "成交额",
    "换手率",
    "价格关系",
    "可比价依据",
    "VWAP输入",
    "交易状态",
    "复权因子",
  ],
  估值: ["PE", "PB", "PS", "总市值", "流通市值", "股息率"],
  财务: ["可见财报", "ROE", "ROA", "毛利率", "净利率", "利润同比", "营收同比"],
  资金: ["主力净额", "主力占比", "资金五档", "主力分档一致性"],
  技术: ["MA20", "MACD"],
};
export const core = Object.values(sections).flat();
export const metricMap: Record<string, string> = {
  日线: "日线",
  技术指标: "MA20",
  资金分档: "资金五档",
  估值: "PB",
  复权因子: "复权因子",
};
export function Cell({ v }: { v?: number[] }) {
  return !v ? (
    <Typography.Text type="secondary">—</Typography.Text>
  ) : (
    <Tooltip
      title={`合格 ${v[0]} / 应有 ${v[1]}，待核实 ${v[2]}，预热中 ${v[3]}`}
    >
      <Tag
        bordered={false}
        color={
          v[1] > v[0] ? "orange" : v[2] ? "gold" : v[1] ? "cyan" : "default"
        }
      >
        {v[1] ? pct(v) : v[2] ? "待核实" : v[3] ? "预热中" : "—"}
      </Tag>
    </Tooltip>
  );
}
type Jump = (issue?: string, symbol?: string, day?: string) => void;
/** 分母为已知应有股日。趋势仅展示实际观测，不用当前数据反填历史检查。 */
export function Overview({
  q,
  jump,
  datasets,
  tasks,
}: {
  q: Quality;
  jump: Jump;
  datasets: () => void;
  tasks: () => void;
}) {
  const [section, setSection] = useState<keyof typeof sections>("行情");
  const [field, setField] = useState("日线");
  const [span, setSpan] = useState(30);
  const daily = q.fields["日线"],
    trend = q.history.slice(-span),
    recent = q.timeline.slice(-14);
  const byDay = trend.length < 2 && (field === "日线" || field === "成交额");
  const cards = [
    {
      icon: <DatabaseOutlined />,
      title: "已检查股票",
      value: q.checked.toLocaleString(),
      hint: "范围内 " + q.total.toLocaleString() + " 只",
      run: () => jump(),
    },
    {
      icon: <CheckCircleOutlined />,
      title: "日线完整率",
      value: pct(daily),
      hint: daily?.[1]
        ? `${daily[0].toLocaleString()} / ${daily[1].toLocaleString()} 股日`
        : "暂无已知应有交易日",
      run: () => jump("日线"),
    },
    {
      icon: <WarningOutlined />,
      title: "需关注股票",
      value: q.checked ? q.bad.toLocaleString() : "—",
      hint: "含缺项及待核实，已去重",
      run: () => jump("异常"),
    },
    {
      icon: <CalendarOutlined />,
      title: "日历未知",
      value: q.checked ? q.unknown.toLocaleString() : "—",
      hint: "股日 · 不计入缺口",
      run: () => jump("日历未知"),
    },
  ];
  return (
    <div className="qm">
      <div className="qm-cards">
        {cards.map((c) => (
          <button key={c.title} onClick={c.run}>
            <span className="qm-icon">{c.icon}</span>
            {c.title}
            <strong>{c.value}</strong>
            <small>
              {c.hint} <ArrowRightOutlined />
            </small>
          </button>
        ))}
      </div>
      {q.timely[1] > 0 && (
        <div className="qm-latest">
          <b>最新日线到齐率</b>
          <Progress percent={percent(q.timely) ?? 0} size="small" />
          <span>
            {q.timely[0]} / {q.timely[1]} 只 · 各股最近已知应交易日
          </span>
          <Button type="link" onClick={() => jump("最新日线未到")}>
            查看未到齐
          </Button>
        </div>
      )}
      {!q.configured ? (
        <Alert type="info" showIcon message="请在全市场行情计划中配置日线。" />
      ) : q.running || q.checked < q.total ? (
        <Alert
          type="info"
          showIcon
          message={
            q.running
              ? "正在分批核对本地数据，以下结果可能尚未更新完毕。"
              : "部分证券尚未检查，请前往「计划任务 → 数据质量检查」执行检查。"
          }
        />
      ) : null}
      <div className="qm-grid">
        <Card
          title="核心字段完整度"
          extra={
            <Button type="link" onClick={datasets}>
              数据集状态
            </Button>
          }
        >
          <Select
            aria-label="核心字段类别"
            style={{ width: 120 }}
            value={section}
            onChange={setSection}
            options={Object.keys(sections).map((value) => ({ value }))}
          />
          {sections[section].map((k) => {
            const v = q.fields[k],
              n = percent(v);
            return (
              <button
                className="qm-bar"
                key={k}
                disabled={!v?.[1]}
                onClick={() => jump(k)}
                title={
                  v
                    ? `合格 ${v[0]} / 应有 ${v[1]}，点击查看缺失股票`
                    : "计划范围外或无样本"
                }
              >
                <span>{k}</span>
                <Progress
                  size="small"
                  percent={n ?? 0}
                  showInfo={false}
                  strokeColor={
                    n != null && n < 95 ? "#dc9437" : "var(--gl-primary)"
                  }
                />
                <b>
                  {n == null
                    ? v?.[3]
                      ? "预热中"
                      : v?.[2]
                        ? "待核实"
                        : "—"
                    : n + "%"}
                </b>
              </button>
            );
          })}
          <small>点击指标查看缺项。未配置或没有适用样本时显示 —。</small>
        </Card>
        <Card
          title="质量趋势"
          extra={
            <Segmented options={[7, 30, 90]} value={span} onChange={setSpan} />
          }
        >
          <Space wrap>
            <Select
              style={{ width: 124 }}
              value={field}
              onChange={setField}
              options={core.map((value) => ({ value }))}
            />
            <small>
              {byDay
                ? "交易日覆盖 · 最多 30 个股日样本 / 股"
                : "最近 " + span + " 次每日检查 · 全市场计划"}
            </small>
          </Space>
          <Trend
            values={
              byDay
                ? q.timeline.slice(-span).map((r) => ({
                    day: r.day,
                    v: percent([
                      field === "日线" ? r.daily : r.amount,
                      r.expected,
                    ]),
                  }))
                : trend.map((r) => ({
                    day: r.day,
                    v: percent(r.metrics.fields[field]),
                  }))
            }
          />
          <div className="qm-line">
            <b>近期缺口热力图</b>
            <small>每格为缺失股票数</small>
          </div>
          {recent.length ? (
            <div className="qm-heat">
              {["日线", "成交额"].map((k, i) => (
                <div key={k}>
                  <span>{k}</span>
                  {recent.map((r) => {
                    const n = r.expected - (i ? r.amount : r.daily);
                    return (
                      <Tooltip
                        key={r.day}
                        title={r.day + " · 缺 " + n + " / " + r.expected}
                      >
                        <button
                          className={n ? "gap" : ""}
                          aria-label={r.day + " " + k + " 缺 " + n + " 只"}
                          style={
                            n
                              ? {
                                  background:
                                    "rgba(229,137,39," +
                                    (0.12 + (0.35 * n) / r.expected) +
                                    ")",
                                }
                              : undefined
                          }
                          onClick={() => jump(k, "", r.day)}
                        >
                          {n}
                        </button>
                      </Tooltip>
                    );
                  })}
                </div>
              ))}
              <div>
                <span>日期</span>
                {recent.map((r) => (
                  <small key={r.day}>{r.day.slice(8)}</small>
                ))}
              </div>
              <small>
                {recent[0].day} 至 {recent.at(-1)?.day} · 各股最近 30
                个应有交易日内
              </small>
            </div>
          ) : (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="暂无交易日样本"
            />
          )}
        </Card>
      </div>
      <div className="qm-grid">
        <Card
          title="优先检查"
          extra={
            <Button type="link" onClick={() => jump("异常")}>
              全部异常
            </Button>
          }
        >
          {!q.risk.length ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={q.checked ? "已检查范围暂无异常" : "暂无检查结果"}
            />
          ) : (
            q.risk.map((r) => (
              <button
                className="qm-risk"
                key={r.symbol}
                onClick={() => jump("", r.symbol)}
              >
                <span>
                  {r.name || r.symbol} <small>{r.symbol}</small>
                </span>
                <span>
                  {r.issues.slice(0, 2).join("、") || "待核实"}
                  {r.issues.length > 2 ? " 等" : ""} ›
                </span>
              </button>
            ))
          )}
        </Card>
        <Card
          title="采集进度"
          extra={
            <Button type="link" onClick={tasks}>
              任务中心
            </Button>
          }
        >
          {!q.tasks.length ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="当前没有排队或运行中的采集任务"
            />
          ) : (
            q.tasks.map((t) => (
              <div key={t.id}>
                <div className="qm-line">
                  <b>
                    {groups[t.code] ?? t.code} · #{t.id}
                  </b>
                  <small>{t.state === "queued" ? "排队中" : "执行中"}</small>
                </div>
                <Progress percent={t.progress} status="active" />
              </div>
            ))
          )}
          <small>任务进度由执行器上报，完整度按实际入库数据独立计算。</small>
        </Card>
      </div>
    </div>
  );
}
function Trend({
  values,
  capacity = false,
}: {
  values: { day: string; v: number | null }[];
  capacity?: boolean;
}) {
  const valid = values.filter((d) => d.v != null);
  if (!valid.length)
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="暂无可比历史，请先积累检查记录"
      />
    );
  const max = capacity ? Math.max(1, ...valid.map((d) => d.v!)) : 100;
  return (
    <div className="qm-trend">
      <div className="qm-line">
        <small>{values[0].day}</small>
        <b>{capacity ? bytes(valid.at(-1)!.v!) : valid.at(-1)!.v + "%"}</b>
        <small>{values.at(-1)?.day}</small>
      </div>
      <div className="qm-chart">
        {values.map((d) => (
          <Tooltip
            key={d.day}
            title={
              d.day +
              " · " +
              (d.v == null ? "无样本" : capacity ? bytes(d.v) : d.v + "%")
            }
          >
            <span
              style={{
                height: ((d.v ?? 0) / max) * 100 + "%",
                opacity: d.v == null ? 0 : 1,
              }}
            />
          </Tooltip>
        ))}
      </div>
    </div>
  );
}
/** 实际容量取自清单或 PostgreSQL 表及索引，不计未引用文件。 */
export function Storage({
  data,
  history,
}: {
  data: { dataset: string; bytes: number; storage: string }[];
  history: Quality["history"];
}) {
  const total = data.reduce((s, r) => s + r.bytes, 0),
    files = data.reduce(
      (s, r) => s + (r.storage === "Parquet" ? r.bytes : 0),
      0,
    );
  return (
    <div className="qm-grid">
      <Card title="数据集容量" extra={bytes(total)}>
        <Space size="large" wrap>
          <Progress
            type="circle"
            size={105}
            percent={total ? Math.round((files * 100) / total) : 0}
            format={(p) => p + "%"}
            strokeColor="var(--gl-primary)"
            trailColor="#89a9df"
          />
          <div>
            Parquet　{bytes(files)}
            <br />
            PostgreSQL　{bytes(total - files)}
            <br />
            <small>仅统计登记的数据集</small>
          </div>
        </Space>
        <Trend
          capacity
          values={history.slice(-30).map((r) => ({
            day: r.day,
            v: Object.values(r.metrics.sizes).reduce((a, b) => a + b, 0),
          }))}
        />
      </Card>
      <Card title="容量前十">
        <div style={{ maxHeight: 268, overflow: "auto" }}>
          {[...data]
            .sort((a, b) => b.bytes - a.bytes)
            .slice(0, 10)
            .map((r) => (
              <div className="qm-bar" key={r.dataset}>
                <span>{datasetLabel(r.dataset)}</span>
                <Progress
                  percent={total ? (100 * r.bytes) / total : 0}
                  showInfo={false}
                  size="small"
                />
                <small>{bytes(r.bytes)}</small>
              </div>
            ))}
        </div>
      </Card>
    </div>
  );
}
/** 根据本次窗口的依赖项判断可用性，缺少口径或日历时不宣称完整。 */
export function StockQuality({
  data,
  watched,
  symbol,
  configure,
}: {
  data: Inspection;
  watched: boolean;
  symbol: string;
  configure: () => void;
}) {
  const [only, setOnly] = useState("异常日期");
  const fields = Object.keys(data.metrics);
  const refresh = useMutation({
    mutationFn: (dataset: string) =>
      request<{ job_id: number | null }>(
        dataset === "行情快照" ? "watchlist/refresh" : "monitor/repair/run",
        "POST",
        dataset === "行情快照" ? { symbols: [symbol] } : { symbol, dataset },
      ),
  });
  const scenarios: Record<string, string[]> = {
    "K 线": ["日线", "开盘", "最高", "最低", "收盘"],
    技术分析: ["日线", "MA20", "MACD"],
    估值分析: sections.估值,
    财务分析: sections.财务,
    主力资金: ["主力净额", "主力占比"],
    回测基础行情: [
      "日线",
      "收盘",
      "成交量",
      "成交额",
      "价格关系",
      "可比价依据",
      "交易状态",
    ],
  };
  const problems = data.matrix.filter(
    (r) =>
      r.status === "日历未知" ||
      Object.values(r.fields ?? {}).some((v) =>
        ["缺失", "不一致", "缺日线", "待核实"].includes(v),
      ),
  );
  const options = [
    "行情快照",
    ...Object.keys(data.points),
    ...Object.keys(metricMap).filter(
      (ds) => ds !== "日线" && data.metrics[metricMap[ds]],
    ),
  ];
  return (
    <div className="qm">
      <Space wrap>
        {Object.entries(scenarios).map(([k, labels]) => {
          let states = labels.map((x) => data.metrics[x]);
          const reason = states.some((x) => x && x[0] < x[1])
            ? "有缺项"
            : states.some((x) => !x || !x[1])
              ? "样本不足"
              : states.some((x) => x[2]) || data.unknown
                ? "待核实"
                : "齐全";
          return (
            <Tooltip key={k} title={labels.join("、")}>
              <Tag
                color={
                  reason === "齐全"
                    ? "cyan"
                    : reason === "有缺项"
                      ? "orange"
                      : "default"
                }
              >
                {k} · {reason}
              </Tag>
            </Tooltip>
          );
        })}
      </Space>
      <small>
        只核对上述场景所需的本地字段，不代表策略已通过回测验证。未知日历{" "}
        {data.unknown} 天。
        {Object.entries(data.points).map(
          ([k, v]) =>
            "　" +
            (k === "指标" ? "财务报告期" : k + "生效日") +
            " " +
            (v ?? "未收到"),
        )}
      </small>
      <div className="qm-metrics">
        {core
          .filter((k) => fields.includes(k))
          .map((k) => (
            <div key={k}>
              {k} <Cell v={data.metrics[k]} />
              <small>
                {data.metrics[k][0]} / {data.metrics[k][1]} 合格
              </small>
            </div>
          ))}
      </div>
      <div className="qm-line">
        <b>逐日核对</b>
        <Segmented
          options={["异常日期", "全部日期"]}
          value={only}
          onChange={setOnly}
        />
      </div>
      <Table
        size="small"
        rowKey="day"
        scroll={{ x: 360 + fields.length * 90 }}
        dataSource={only === "异常日期" ? problems : data.matrix}
        pagination={{ defaultPageSize: 8, showTotal: (n) => n + " 天" }}
        columns={[
          { title: "日期", fixed: "left", width: 115, dataIndex: "day" },
          { title: "状态", dataIndex: "status", width: 100 },
          ...core
            .filter((k) => fields.includes(k))
            .map((k) => ({
              title: k,
              render: (_: unknown, r: Inspection["matrix"][number]) => {
                const v = r.fields?.[k];
                return v ? (
                  <Tag
                    color={
                      v === "齐全"
                        ? "cyan"
                        : v === "缺失" || v === "不一致"
                          ? "red"
                          : v === "缺日线"
                            ? "orange"
                            : "default"
                    }
                  >
                    {v}
                  </Tag>
                ) : (
                  "—"
                );
              },
            })),
        ]}
      />
      <small>
        不在计划范围的项目显示 —。估值倍数或股息率
        为空时需核实适用性。财务从披露后的首个交易日起使用。资金五档核对各档净额，同源同口径的主力净额与大单、超大单之和相差不超过
        1 元为合格。MA20 和 MACD 分别从第 20、34 根日线开始检查。
      </small>
      <Space wrap>
        {watched &&
          options.map((ds) => (
            <Popconfirm
              key={ds}
              title={
                ds === "行情快照"
                  ? "刷新当前股票快照？"
                  : ds === "技术指标"
                    ? "根据本地日线重算技术指标和当前版本评分？"
                    : "重新同步当前股票的" + datasetLabel(ds) + "？"
              }
              description={
                ds === "行情快照"
                  ? symbol
                  : ds === "技术指标"
                    ? symbol + " · 使用已收盘的本地历史日线。"
                    : symbol + " · 按单股任务近十年范围执行，不限当前筛选日期。"
              }
              onConfirm={() => refresh.mutate(ds)}
            >
              <Button disabled={refresh.isPending}>
                {ds === "技术指标" ? "重算技术指标" : "同步" + datasetLabel(ds)}
              </Button>
            </Popconfirm>
          ))}
        <Button onClick={configure}>计划与数据源</Button>
      </Space>
      {refresh.error && <Alert type="error" message={refresh.error.message} />}
      {refresh.data && (
        <Alert
          type="info"
          message={
            refresh.data.job_id
              ? "任务 #" +
                refresh.data.job_id +
                " 已提交，完成后可到计划任务重新检查。"
              : "当前没有可刷新的自选股"
          }
        />
      )}
    </div>
  );
}
