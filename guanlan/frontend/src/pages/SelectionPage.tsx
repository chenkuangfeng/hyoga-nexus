import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Drawer,
  Empty,
  Flex,
  Form,
  InputNumber,
  Row,
  Select,
  Space,
  Spin,
  Statistic,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { request } from "../api";

type Rules = {
  automatic: boolean;
  include_bj: boolean;
  breakout: boolean;
  pullback: boolean;
  amount: number;
  volume_ratio: number;
  shrink: number;
  limit: number;
  per_sector: number;
};
type Candidate = {
  symbol: string;
  name: string;
  sector: string;
  excluded: string;
  ranks: Record<string, number>;
  scores: Record<string, number>;
  ma: number;
  price: number;
  ratio: number;
  amount: number;
  change: number;
  distance: number;
  turnover: number | null;
  high: number;
};
type Run = { id: number; day: string; bj: boolean };
type Detail = {
  day: string;
  report: {
    prediction?: {
      error?: string;
      model?: number;
      through?: string;
      groups?: Record<string, string[]>;
      values?: Record<
        string,
        { base: number; total: number; correction?: number }
      >;
    };
    pool: Candidate[];
    counts: Record<string, number>;
    rules: Rules;
    version: string;
    total: number;
  };
  prior: { day: string; pool: Candidate[] } | null;
  outcomes: {
    horizon: number;
    target: string;
    returns: Record<string, number | null>;
  }[];
};
const pct = (n: number | null | undefined) =>
  n == null ? "—" : (n * 100).toFixed(2) + "%";
const statuses = [
  ["automatic", "盘后自动执行"],
  ["include_bj", "纳入北交所（需导入日历）"],
  ["breakout", "放量突破"],
  ["pullback", "缩量回调"],
];
const limits = [
  ["amount", "20 日均成交额下限（万元）", 0, 10000000, 1],
  ["volume_ratio", "突破量比下限", 1, 20, 0.1],
  ["shrink", "回调量比上限", 0.01, 1, 0.05],
  ["limit", "精选数量上限", 1, 50, 1],
  ["per_sector", "同行业上限", 1, 50, 1],
] as const;

/** 浏览冻结实验。历史设置与当前待运行参数分别展示。 */
export function SelectionPage({
  active,
  onOpenStock,
}: {
  active: boolean;
  onOpenStock: (r: Candidate) => void;
}) {
  const { message } = App.useApp();
  const explain = useMutation({
    mutationFn: (run: number) =>
      request<{ text: string }>("quant/explain/" + run, "POST"),
    onError: (e) => message.error(e.message),
  });
  const [id, setId] = useState<number>();
  const [tab, setTab] = useState("picks");
  const [open, setOpen] = useState(false);
  const dir = useQuery({
    queryKey: ["selection"],
    enabled: active,
    refetchInterval: active ? 60000 : false,
    queryFn: () =>
      request<{ rules: Rules; runs: Run[]; error?: string }>("selection"),
  });
  const current = id ?? dir.data?.runs[0]?.id;
  const detail = useQuery({
    queryKey: ["selection", current],
    enabled: active && !!current,
    refetchInterval: active ? 60000 : false,
    queryFn: () => request<Detail>("selection/" + current),
  });
  const run = useMutation({
    mutationFn: () =>
      request<{ id?: number; error?: string }>("selection/run", "POST"),
    onSuccess: async (res) => {
      await dir.refetch();
      if (res?.error) message.warning(res.error);
      if (res?.id) {
        setId(res.id);
        setTab("picks");
        message.success("已读取本次实验清单");
      }
    },
    onError: (e) => message.error(e.message),
  });
  const save = useMutation({
    mutationFn: (v: Rules) => request("selection/settings", "PUT", v),
    onSuccess: async () => {
      await dir.refetch();
      setOpen(false);
      message.success("设置已保存，下次执行生效");
    },
    onError: (e) => message.error(e.message),
  });
  const data = detail.data,
    r = data?.report,
    pool = r?.pool ?? [],
    picks = pool.filter((x) => !x.excluded),
    prior = data?.prior?.pool.filter((x) => !x.excluded) ?? [],
    removed = prior.filter((x) => !picks.some((p) => p.symbol === x.symbol)),
    both = pool.filter((x) => Object.keys(x.ranks).length > 1);
  const error = dir.error || detail.error;
  return (
    <Flex vertical gap={12}>
      <Card size="small">
        <Flex wrap gap={12} align="center" justify="space-between">
          <Space wrap>
            <Typography.Title level={4} style={{ margin: 0 }}>
              智能选股
            </Typography.Title>
            <Tag color="gold">盘后实验</Tag>
            <Tag>{dir.data?.rules.automatic ? "自动执行" : "手动执行"}</Tag>
          </Space>
          <Space wrap>
            <Select
              aria-label="历史精选"
              placeholder="历史精选"
              style={{ width: 230 }}
              value={current}
              onChange={setId}
              options={dir.data?.runs.map((x) => ({
                value: x.id,
                label: x.day + " · " + (x.bj ? "沪深京" : "沪深") + " #" + x.id,
              }))}
            />
            <Button
              disabled={!dir.data || run.isPending}
              onClick={() => setOpen(true)}
            >
              选股设置
            </Button>
            <Button
              loading={explain.isPending}
              disabled={!current || !picks.length}
              onClick={() => current && explain.mutate(current)}
            >
              本机 AI 解读
            </Button>
            <Button
              type="primary"
              loading={run.isPending}
              disabled={!dir.data || save.isPending}
              onClick={() => run.mutate()}
            >
              执行选股
            </Button>
          </Space>
        </Flex>
      </Card>
      {explain.data && explain.variables === current && (
        <Card
          title="本机模型解读 · 仅依据本版选股数据"
          extra={<Button onClick={() => explain.reset()}>收起</Button>}
        >
          <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>
            {explain.data.text}
          </Typography.Paragraph>
        </Card>
      )}
      {error && (
        <Alert
          type="error"
          showIcon
          message={error.message}
          action={
            <Button
              onClick={() => {
                dir.refetch();
                if (current) detail.refetch();
              }}
            >
              重试
            </Button>
          }
        />
      )}
      {dir.data?.error && (
        <Alert
          type="warning"
          showIcon
          message={dir.data.error}
          description="请检查本地日历、名录、交易状态与日线。已有清单仍按原交易日展示。"
        />
      )}
      {dir.isLoading || detail.isLoading ? (
        <Spin />
      ) : r && data ? (
        <>
          <Card size="small">
            <Row gutter={[12, 12]}>
              {[
                ["本地名录", r.total],
                ["策略命中", r.counts["命中"] ?? 0],
                ["去重候选", pool.length],
                ["精选", picks.length],
                [
                  "较上期新增",
                  data.prior
                    ? picks.length - prior.length + removed.length
                    : "—",
                ],
              ].map(([title, value]) => (
                <Col key={title} xs={12} md={4} flex="auto">
                  <Statistic title={title} value={value} />
                </Col>
              ))}
            </Row>
          </Card>
          <Card size="small">
            <Typography.Text type="secondary">
              {data.day} · {r.version} ·{" "}
              {r.rules.include_bj ? "沪深京" : "沪深"} · 每行业最多{" "}
              {r.rules.per_sector} 只 ·{" "}
              {data.prior
                ? "对比同参数上期 " + data.prior.day
                : "暂无同参数上期"}
            </Typography.Text>
            {r.prediction && (
              <Alert
                type={r.prediction.error ? "warning" : "info"}
                message={
                  r.prediction.error ||
                  "旁路预测 #" +
                    r.prediction.model +
                    " · 数据截至 " +
                    r.prediction.through +
                    " · T+5 同池超额收益，不参与规则排序"
                }
              />
            )}
            <Tabs
              activeKey={tab}
              onChange={setTab}
              items={[
                { key: "picks", label: "每日精选 " + picks.length },
                { key: "pool", label: "候选池 " + pool.length },
                { key: "both", label: "多策略共振 " + both.length },
                { key: "removed", label: "移出 " + removed.length },
                { key: "flow", label: "筛选过程" },
                { key: "returns", label: "表现跟踪" },
              ]}
            />
            {tab === "flow" ? (
              <Flex vertical gap={12}>
                <Typography.Text>
                  20 日均成交额 ≥ {r.rules.amount} 万元。各策略取前
                  50，合并后按最佳名次、成交额和代码排序。
                </Typography.Text>
                {r.rules.breakout && (
                  <div>
                    放量突破 · 量比 ≥ {r.rules.volume_ratio}，换手 ≥ 3%，涨幅 2%
                    至 9.9%，站上 MA20，收盘不低于此前 20 日最高价的 99%。
                  </div>
                )}
                {r.rules.pullback && (
                  <div>
                    缩量回调 · 量比 ≤ {r.rules.shrink}，MA20 向上，收盘回落且距
                    MA20 不超过 3%。
                  </div>
                )}
                <Space wrap>
                  {Object.entries(r.counts).map(([k, v]) => (
                    <Tag key={k}>
                      {k} {v}
                    </Tag>
                  ))}
                </Space>
                <div>
                  命中 {r.counts["命中"] ?? 0} → 去重候选 {pool.length} →
                  风险与行业限制后精选 {picks.length} / {r.rules.limit}
                </div>
              </Flex>
            ) : tab === "returns" ? (
              <>
                <Alert message="观察收益按次日开盘至第 N 个交易日收盘计算，未扣成本，不代表可成交收益。缺行情显示缺失。" />
                {r.prediction?.groups && (
                  <Table
                    size="small"
                    pagination={false}
                    rowKey="key"
                    scroll={{ x: 720 }}
                    dataSource={Object.entries(r.prediction.groups).map(
                      ([key, symbols]) => ({ key, symbols }),
                    )}
                    columns={[
                      {
                        title: "同日等权对照",
                        render: (_, x) => (
                          <span title={x.symbols.join("、")}>
                            {x.key === "rule"
                              ? "规则"
                              : x.key === "base"
                                ? "通用"
                                : "通用 + 个股修正"}{" "}
                            · {x.symbols.length} 只
                          </span>
                        ),
                      },
                      ...[1, 3, 5, 10, 20].map((n) => ({
                        title: "T+" + n,
                        render: (_: unknown, x: { symbols: string[] }) => {
                          const t = data.outcomes.find((o) => o.horizon === n);
                          if (!t) return "待结算";
                          const a = x.symbols
                            .map((s) => t.returns[s])
                            .filter((v): v is number => v != null);
                          if (!a.length) return "—";
                          return a.length === x.symbols.length
                            ? pct(a.reduce((sum, v) => sum + v, 0) / a.length)
                            : "缺失 · 有效 " + a.length;
                        },
                      })),
                    ]}
                  />
                )}
                <Table
                  rowKey="symbol"
                  scroll={{ x: 720 }}
                  dataSource={pool}
                  columns={[
                    {
                      title: "候选股票",
                      render: (_, x) => x.name + " " + x.symbol,
                    },
                    ...[1, 3, 5, 10, 20].map((n) => ({
                      title: "T+" + n,
                      render: (_: unknown, x: Candidate) => {
                        const t = data.outcomes.find((o) => o.horizon === n);
                        return t
                          ? t.returns[x.symbol] == null
                            ? "缺失"
                            : pct(t.returns[x.symbol])
                          : "待结算";
                      },
                    })),
                  ]}
                />
              </>
            ) : (
              <Table<Candidate>
                size="small"
                rowKey="symbol"
                scroll={{ x: 840 }}
                dataSource={
                  tab === "pool"
                    ? pool
                    : tab === "both"
                      ? both
                      : tab === "removed"
                        ? removed
                        : picks
                }
                locale={{ emptyText: "该分组暂无股票" }}
                expandable={{
                  expandedRowRender: (x) => (
                    <Space wrap>
                      收盘 {x.price.toFixed(2)} · MA20 {x.ma.toFixed(2)} ·
                      均线偏离 {pct(x.distance)} · 前 20 日高点{" "}
                      {x.high.toFixed(2)} · 换手 {pct(x.turnover)} · 20
                      日均成交额 {(x.amount / 1e8).toFixed(2)} 亿
                    </Space>
                  ),
                }}
                columns={[
                  {
                    title: "股票",
                    render: (_, x) => (
                      <Button type="link" onClick={() => onOpenStock(x)}>
                        {x.name} {x.symbol}
                      </Button>
                    ),
                  },
                  { title: "行业", dataIndex: "sector" },
                  {
                    title: "策略内排名 · 规则分",
                    render: (_, x) => (
                      <Space wrap>
                        {Object.entries(x.ranks).map(([k, v]) => (
                          <Tag
                            key={k}
                            color={k === "放量突破" ? "blue" : "cyan"}
                          >
                            {k} #{v} · {x.scores[k].toFixed(1)}
                          </Tag>
                        ))}
                      </Space>
                    ),
                  },
                  { title: "涨幅", render: (_, x) => pct(x.change) },
                  { title: "量比", render: (_, x) => x.ratio.toFixed(2) },
                  {
                    title: "预测超额",
                    hidden: !r.prediction?.values || tab === "removed",
                    render: (_, x) =>
                      pct(r.prediction?.values?.[x.symbol]?.total),
                  },
                  {
                    title: "状态",
                    render: (_, x) =>
                      tab === "removed"
                        ? pool.find((p) => p.symbol === x.symbol)?.excluded ||
                          "未进候选"
                        : x.excluded ||
                          (!data.prior
                            ? "精选"
                            : prior.some((p) => p.symbol === x.symbol)
                              ? "连续入选"
                              : "新入选"),
                  },
                ]}
              />
            )}
          </Card>
        </>
      ) : (
        !error && (
          <Card>
            <Empty description="暂无实验清单。请先准备交易日历、证券名录、交易状态及最近 21 个交易日的日线，再执行选股。" />
          </Card>
        )
      )}
      <Drawer
        title="选股设置"
        open={open}
        onClose={() => setOpen(false)}
        destroyOnHidden
      >
        <Form
          layout="vertical"
          initialValues={dir.data?.rules}
          onFinish={(v) => {
            if (!v.breakout && !v.pullback) {
              message.warning("请至少启用一个策略");
              return;
            }
            save.mutate(v);
          }}
        >
          {statuses.map(([k, label]) => (
            <Form.Item key={k} name={k} label={label} valuePropName="checked">
              <Switch aria-label={label} />
            </Form.Item>
          ))}
          {limits.map(([k, label, min, max, step]) => (
            <Form.Item
              key={k}
              name={k}
              label={label}
              rules={[{ required: true }]}
            >
              <InputNumber
                min={min}
                max={max}
                step={step}
                precision={step === 1 ? 0 : 2}
              />
            </Form.Item>
          ))}
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            保存设置
          </Button>
        </Form>
      </Drawer>
    </Flex>
  );
}
