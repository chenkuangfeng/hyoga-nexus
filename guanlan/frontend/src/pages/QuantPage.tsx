import { FactorDirectory } from "../features/quant/FactorDirectory";
import { Compare } from "../features/quant/Compare";
import { PersonalReport, type PersonalResult } from "./PersonalQuant";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Flex,
  Form,
  Input,
  InputNumber,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { request } from "../api";
const types = {
  market: "通用模型训练",
  personal: "个股修正",
  factor: "因子分析",
  replay: "历史回测",
  optimize: "策略优化",
};
type Kind = keyof typeof types;
type Factor = { group: string; formula: string };
type Job = {
  id: number;
  state: "running" | "queued" | "done" | "cancelled" | "error";
  error: string;
  request: {
    params: {
      kind: Kind;
      end: string;
      days: number;
      factor: string;
      cost: number;
    };
    rules: { include_bj: boolean };
  };
};
type Metric = {
  count: number;
  win: number;
  net: number;
  mean: number;
  random95: number;
  excess: number;
  drawdown: number;
  missing: number;
  blocked: number;
  invalid_exit: boolean;
  curve: { day: string; nav: number; picked: number }[];
};
type Trial = {
  passed: boolean;
  rules: { volume_ratio: number; shrink: number };
  development: Metric;
  test?: Metric;
  stress: number;
  regimes: Record<string, number>;
};
type Model = {
  id: number;
  scope: string;
  parent?: number;
  through: string;
  active: boolean;
};
type Task = {
  title: string;
  algorithm: string;
  horizon: number;
  target: string;
};
type Fold = {
  start: string;
  end: string;
  through: string;
  rank_ic: number;
  signals: number;
  rule: number;
  model: number;
  market: number;
};
type Result = PersonalResult & {
  passed: boolean;
  count: number;
  folds: Fold[];
  target: string;
  importance: Record<string, number>;
  days: number;
  coverage: number;
  ic: number;
  rank_ic: number;
  icir: number;
  layers: number[];
  periods: number[];
  event?: string;
  single?: number[];
  best: number;
  trials: Trial[];
  test_start: string;
  prefix_checked?: boolean;
  prior_trials?: number;
  prior_runs?: number;
};
const fmt = (x: number, pct = true) =>
  x == null ? "—" : pct ? (x * 100).toFixed(2) + "%" : x.toFixed(4);
const states = {
  queued: "排队",
  running: "运行中",
  done: "已完成",
  cancelled: "已取消",
  error: "未完成",
};
/** 研究结果按任务冻结，策略搜索与独立测试分栏呈现。 */
function Output({ job }: { job: Job & { result: Result } }) {
  const r = job.result,
    p = job.request.params;
  if (job.error) return <Alert type="warning" message={job.error} />;
  if (!r)
    return <Alert message={states[job.state] + " · 请确认 Worker 已运行"} />;
  if (p.kind === "personal") return <PersonalReport data={r} />;
  if (p.kind === "market")
    return (
      <Flex vertical gap={12}>
        <Alert
          type={r.passed ? "success" : "warning"}
          message={
            r.passed
              ? "可审核启用旁路预测，规则清单保持不变"
              : "各折评估不足或平均 Rank IC 非正，未通过"
          }
          description={
            r.target + " · " + r.count + " 个样本 · " + r.days + " 日"
          }
        />
        <Table<Fold>
          size="small"
          rowKey="start"
          dataSource={r.folds}
          pagination={false}
          scroll={{ x: 800 }}
          columns={[
            { title: "训练至", dataIndex: "through" },
            { title: "样本外", render: (_, x) => x.start + " 至 " + x.end },
            { title: "Rank IC", render: (_, x) => fmt(x.rank_ic, false) },
            { title: "候选日期", dataIndex: "signals" },
            ...(["rule", "model", "market"] as const).map((k, i) => ({
              title: ["规则超额", "候选模型超额", "全池直排超额"][i],
              render: (_: unknown, x: Fold) => fmt(x[k]),
            })),
          ]}
        />
        <div>
          特征分裂次数{" "}
          {Object.entries(r.importance)
            .sort((a, b) => b[1] - a[1])
            .map(([k, v]) => (
              <Tag key={k}>
                {k} · {v}
              </Tag>
            ))}
        </div>
      </Flex>
    );
  if (p.kind === "factor")
    return (
      <Descriptions
        column={{ xs: 1, md: 2 }}
        bordered
        size="small"
        items={[
          [
            "研究因子",
            r.event ? p.factor + " + " + r.event + " · 上榜样本 T+2" : p.factor,
          ],
          ...(r.single
            ? [
                [
                  "单因子 Rank IC（通用 / 事件）",
                  r.single.map((x) => fmt(x, false)).join(" / "),
                ],
              ]
            : []),
          ["有效日期", r.days],
          ["样本覆盖", fmt(r.coverage)],
          ["IC", fmt(r.ic, false)],
          ["Rank IC", fmt(r.rank_ic, false)],
          ["ICIR", fmt(r.icir, false)],
          ["低至高五组收益", r.layers.map((x) => fmt(x)).join(" / ")],
          [
            "前中后三段 Rank IC",
            r.periods.map((x) => fmt(x, false)).join(" / "),
          ],
        ].map(([label, children]) => ({ label, children }))}
      />
    );
  const best = r.trials[r.best];
  return (
    <Flex vertical gap={12}>
      <Alert
        message={
          "测试段从 " +
          r.test_start +
          " 开始 · 仅比较基线和开发段入围参数 · 单边成本 " +
          p.cost +
          " 基点"
        }
        description="历史重建使用当前可见修订。T+5 观察收益未扣费。模拟组合每五日调仓，缺成交边界时不确认买入，无法退出时净值不可用。"
      />
      {r.prefix_checked && (
        <Alert
          type={r.prior_runs ? "warning" : "info"}
          message={
            "已核对截断未来数据后的历史信号 · 本轮 " +
            r.trials.length +
            " 组参数 · 同市场重叠测试期已有 " +
            r.prior_runs +
            " 次研究、" +
            r.prior_trials +
            " 组参数"
          }
          description={
            r.prior_runs
              ? "测试期已使用，重复比较不能视为全新样本外证据。"
              : undefined
          }
        />
      )}
      <Table<Trial>
        rowKey={(x) => String(r.trials.indexOf(x))}
        size="small"
        scroll={{ x: 960 }}
        dataSource={r.trials}
        pagination={false}
        columns={[
          {
            title: "参数",
            render: (_, x, i) => (
              <>
                {i === 0 ? "基线" : "实验 " + i}{" "}
                {i === r.best && <Tag>入围</Tag>} {x.rules.volume_ratio} /{" "}
                {x.rules.shrink}
              </>
            ),
          },
          { title: "开发段超额", render: (_, x) => fmt(x.development.excess) },
          { title: "测试样本", render: (_, x) => x.test?.count ?? "—" },
          { title: "胜率", render: (_, x) => (x.test ? fmt(x.test.win) : "—") },
          {
            title: "均收益",
            render: (_, x) => (x.test ? fmt(x.test.mean) : "—"),
          },
          {
            title: "随机对照 P95",
            render: (_, x) => (x.test ? fmt(x.test.random95) : "—"),
          },
          {
            title: "等权组合净收益",
            render: (_, x) => (x.test ? fmt(x.test.net) : "—"),
          },
          {
            title: "最大回撤",
            render: (_, x) => (x.test ? fmt(x.test.drawdown) : "—"),
          },
          { title: "双倍成本", render: (_, x) => fmt(x.stress) },
        ]}
      />
      {best.test && (
        <Typography.Text>
          测试段超额 · 上涨期 {fmt(best.regimes.上涨)} / 走弱期{" "}
          {fmt(best.regimes.走弱)} · 缺失 {best.test.missing} · 未确认买入{" "}
          {best.test.blocked} {best.test.invalid_exit && " · 无法退出"}
        </Typography.Text>
      )}
      {best.test && (
        <Table
          size="small"
          rowKey="day"
          dataSource={best.test.curve}
          columns={[
            { title: "信号日", dataIndex: "day" },
            { title: "入选数量", dataIndex: "picked" },
            { title: "期末净值", render: (_, x) => fmt(x.nav, false) },
          ]}
        />
      )}
    </Flex>
  );
}
/** 仅提交本地后台实验，选取历史任务可查看原参数与结果。 */
export function QuantPage({ page = "home" }: { page?: string }) {
  const headings: Record<string, string> = {
    home: "研究工作台",
    factors: "因子中心",
    lab: "因子实验室",
    strategies: "策略研究",
    backtests: "回测中心",
    models: "模型中心",
    reports: "研究报告",
  };
  const preset: Record<string, Kind> = {
    strategies: "optimize",
    backtests: "replay",
    models: "market",
  };
  const [selected, setSelected] = useState<number>();
  const [idea, setIdea] = useState("");
  const [copy] = useState<Partial<Job["request"]["params"]>>(() => {
    if (page !== "home") return {};
    try {
      const saved = sessionStorage.getItem("gl.quant.copy");
      sessionStorage.removeItem("gl.quant.copy");
      return saved ? JSON.parse(saved) : {};
    } catch {
      return {};
    }
  });
  const [kind, setKind] = useState<Kind>(copy.kind ?? preset[page] ?? "factor");
  const [factor, setFactor] = useState(copy.factor ?? "ROC20");
  const [tab, setTab] = useState(
    page === "factors" ? "lib" : page === "models" ? "models" : "run",
  );
  const { message } = App.useApp();
  const dir = useQuery({
    queryKey: ["quant"],
    queryFn: () =>
      request<{
        ai: boolean;
        jobs: Job[];
        models: Model[];
        tasks: Record<string, Task>;
        factors: Record<string, Factor>;
      }>("quant"),
    refetchInterval: (q) =>
      q.state.data?.jobs.some((x) => ["running", "queued"].includes(x.state))
        ? 5000
        : 30000,
  });
  const job = dir.data?.jobs.find((j) => j.id === selected);
  const result = useQuery({
    queryKey: ["quant", selected, job?.state],
    enabled: !!selected,
    queryFn: () => request<Job & { result: Result }>("quant/runs/" + selected),
  });
  const submit = useMutation({
    mutationFn: (values: object) =>
      request<{ id: number }>("quant/runs", "POST", {
        ...values,
        kind,
        factor,
      }),
    onSuccess: (x) => {
      setSelected(x?.id);
      dir.refetch();
    },
    onError: (e) => message.error(e.message),
  });
  const release = useMutation({
    mutationFn: (x: Model) =>
      request("quant/models/" + x.id + "/release?enabled=" + !x.active, "POST"),
    onSuccess: () => {
      dir.refetch();
      message.success("模型状态已更新");
    },
    onError: (e) => message.error(e.message),
  });
  const draft = useMutation({
    mutationFn: () =>
      request<{
        rules: {
          breakout: boolean;
          pullback: boolean;
          volume_ratio: number;
          shrink: number;
          amount: number;
        };
      }>("quant/draft", "POST", {
        idea,
        source: result.data?.result?.trials ? selected : null,
      }),
    onSuccess: () => setKind("optimize"),
    onError: (e) => message.error(e.message),
  });
  const adopt = useMutation({
    mutationFn: () => request("quant/runs/" + selected + "/adopt", "POST"),
    onSuccess: () => message.success("已应用到下次选股"),
    onError: (e) => message.error(e.message),
  });
  const all = Object.entries(dir.data?.factors ?? {}).map(([id, x]) => ({
    id,
    ...x,
  }));
  return (
    <Flex vertical gap={12}>
      <Card
        size="small"
        title={headings[page]}
        extra={<Button onClick={() => dir.refetch()}>刷新</Button>}
      >
        {(dir.error || result.error) && (
          <Alert type="error" message="研究记录读取失败" />
        )}
        {page === "home" && (
          <Flex gap={12} wrap style={{ marginBottom: 16 }}>
            {Object.entries(headings)
              .slice(1)
              .map(([key, name]) => (
                <Button key={key} href={"#/quant/" + key}>
                  {name}
                </Button>
              ))}
          </Flex>
        )}
        {page !== "reports" && (
          <Tabs
            activeKey={tab}
            onChange={setTab}
            items={[
              { key: "run", label: "研究任务" },
              { key: "models", label: "模型管理" },
              { key: "lib", label: "因子实验室 · " + all.length },
            ]}
          />
        )}
        {tab === "models" ? (
          <Flex vertical gap={12}>
            <Table<Task>
              size="small"
              dataSource={Object.values(dir.data?.tasks ?? {})}
              rowKey="title"
              pagination={false}
              columns={[
                { title: "任务", dataIndex: "title" },
                { title: "算法", dataIndex: "algorithm" },
                { title: "周期", render: (_, x) => "T+" + x.horizon },
                { title: "目标", dataIndex: "target" },
              ]}
            />
            <Alert message="龙虎榜由游资分析管理。通用预测仅供对照，切换版本会停用旧版个股修正。" />
            <Table<Model>
              rowKey="id"
              size="small"
              dataSource={dir.data?.models}
              columns={[
                { title: "版本", render: (_, x) => "#" + x.id },
                {
                  title: "范围",
                  render: (_, x) => (x.scope === "market" ? "全市场" : x.scope),
                },
                { title: "训练数据截至", dataIndex: "through" },
                {
                  title: "状态",
                  render: (_, x) => (x.active ? "已启用" : "未启用"),
                },
                {
                  title: "操作",
                  render: (_, x) => (
                    <Space>
                      <Button
                        onClick={() => {
                          setSelected(x.id);
                          setTab("run");
                        }}
                      >
                        报告
                      </Button>
                      <Button
                        disabled={release.isPending}
                        onClick={() => release.mutate(x)}
                      >
                        {x.active ? "停用" : "审核启用"}
                      </Button>
                    </Space>
                  ),
                },
              ]}
            />
          </Flex>
        ) : tab === "lib" ? (
          <FactorDirectory
            items={all}
            study={(key) => {
              setKind("factor");
              setFactor(key);
              setTab("run");
            }}
          />
        ) : (
          <Flex vertical gap={12}>
            {page !== "reports" && dir.data?.ai ? (
              <Space.Compact block>
                <Input
                  value={idea}
                  onChange={(e) => setIdea(e.target.value)}
                  maxLength={800}
                  placeholder={
                    result.data?.result?.trials
                      ? "结合当前实验的开发段提出优化设想"
                      : "输入研究设想，生成双策略实验草稿"
                  }
                />
                <Button
                  disabled={idea.trim().length < 2}
                  loading={draft.isPending}
                  onClick={() => draft.mutate()}
                >
                  本机 AI 生成草稿
                </Button>
              </Space.Compact>
            ) : null}
            {draft.data && (
              <Alert
                type="info"
                message={
                  "实验草稿 · " +
                  (draft.data.rules.breakout
                    ? "突破量比 ≥ " + draft.data.rules.volume_ratio
                    : "") +
                  " " +
                  (draft.data.rules.pullback
                    ? "回调量比 ≤ " + draft.data.rules.shrink
                    : "") +
                  " · 成交额 ≥ " +
                  draft.data.rules.amount +
                  " 万元。仅用于回测和优化。"
                }
                action={<Button onClick={() => draft.reset()}>清除</Button>}
              />
            )}
            {page !== "reports" && (
              <>
                {" "}
                <Typography.Text type="secondary">
                  {kind === "factor"
                    ? "选择通用因子可检验五日收益。附加龙虎榜因子后仅在已结算上榜样本上检验两日收益，按日内分位等权组合。"
                    : kind === "optimize"
                      ? "在开发期搜索量比与缩量阈值，独立测试通过后才可选入正式流程。"
                      : "沿用智能选股的市场与策略配置。研究结果不自动改变每日清单。"}
                </Typography.Text>
                <Form
                  layout="inline"
                  initialValues={{ days: 120, cost: 10, ...copy }}
                  onFinish={(values) =>
                    submit.mutate({
                      ...values,
                      draft_rules: ["replay", "optimize"].includes(kind)
                        ? draft.data?.rules
                        : undefined,
                      end: values.end || null,
                    })
                  }
                  style={{ rowGap: 12 }}
                >
                  <Form.Item label="实验">
                    <Select
                      style={{ width: 160 }}
                      value={kind}
                      onChange={setKind}
                      options={Object.entries(types)
                        .filter(([k]) => k !== "personal")
                        .map(([value, label]) => ({
                          value,
                          label,
                        }))}
                    />
                  </Form.Item>
                  {kind === "factor" ? (
                    <Form.Item label="因子">
                      <Select
                        showSearch
                        style={{ width: 200 }}
                        value={factor}
                        onChange={setFactor}
                        options={all
                          .filter((x) => !x.id.startsWith("dragon."))
                          .map((x) => ({ value: x.id }))}
                      />
                    </Form.Item>
                  ) : kind === "market" ? null : (
                    <Form.Item name="cost" label="单边基点">
                      <InputNumber min={0} max={500} />
                    </Form.Item>
                  )}
                  {kind === "factor" && (
                    <>
                      <Form.Item
                        name="event_factor"
                        label="联合检验"
                        preserve={false}
                      >
                        <Select
                          showSearch
                          allowClear
                          optionFilterProp="label"
                          style={{ width: 245 }}
                          placeholder="可选龙虎榜因子 · 最多310日"
                          options={all
                            .filter(
                              (x) =>
                                x.id.startsWith("dragon.") &&
                                !x.id.startsWith("dragon.F"),
                            )
                            .map((x) => ({
                              value: x.id,
                              label: x.id + " " + x.formula,
                            }))}
                        />
                      </Form.Item>
                      <Form.Item
                        name="event_market"
                        label="事件市场"
                        initialValue="SH"
                        preserve={false}
                      >
                        <Select
                          options={["SH", "SZ", "BJ"].map((value) => ({
                            value,
                          }))}
                        />
                      </Form.Item>
                    </>
                  )}
                  <Form.Item name="days" label="交易日">
                    <InputNumber precision={0} min={45} max={1260} />
                  </Form.Item>
                  <Form.Item name="end" label="截至">
                    <Input type="date" />
                  </Form.Item>
                  <Button
                    type="primary"
                    htmlType="submit"
                    loading={submit.isPending}
                  >
                    提交实验
                  </Button>
                </Form>
              </>
            )}
            {page === "reports" && <Compare jobs={dir.data?.jobs ?? []} />}
            <Table<Job>
              rowKey="id"
              size="small"
              loading={dir.isLoading}
              pagination={{ pageSize: 5 }}
              scroll={{ x: 650 }}
              dataSource={dir.data?.jobs.filter((j) =>
                page === "reports"
                  ? j.state === "done"
                  : page === "home" ||
                    page === "factors" ||
                    j.request.params.kind === (preset[page] ?? "factor") ||
                    j.request.params.kind === kind ||
                    j.id === selected,
              )}
              columns={[
                {
                  title: "任务",
                  render: (_, x) => (
                    <Button type="link" onClick={() => setSelected(x.id)}>
                      #{x.id} {types[x.request.params.kind]}
                    </Button>
                  ),
                },
                {
                  title: "范围",
                  render: (_, x) =>
                    x.request.rules.include_bj ? "沪深京" : "沪深",
                },
                {
                  title: "截至",
                  render: (_, x) =>
                    x.request.params.end +
                    " · " +
                    x.request.params.days +
                    " 日",
                },
                {
                  title: "状态",
                  render: (_, x) => (
                    <Tag
                      color={
                        x.error
                          ? "warning"
                          : x.state === "done"
                            ? "success"
                            : "default"
                      }
                    >
                      {states[x.state]}
                    </Tag>
                  ),
                },
                {
                  title: "操作",
                  render: (_, x) =>
                    ["queued", "running"].includes(x.state) ? (
                      <Button
                        onClick={() =>
                          request("quant/runs/" + x.id + "/cancel", "POST")
                            .then(() => dir.refetch())
                            .catch((e) => message.error(e.message))
                        }
                      >
                        取消
                      </Button>
                    ) : (
                      <Button onClick={() => setSelected(x.id)}>查看</Button>
                    ),
                },
              ]}
            />
          </Flex>
        )}
      </Card>
      {tab === "run" && selected && (
        <Card title={"研究结果 #" + selected} loading={result.isLoading}>
          {result.data && <Output job={result.data} />}
          {result.data?.result?.trials && (
            <Button
              disabled={
                !result.data.result.trials[result.data.result.best].passed
              }
              loading={adopt.isPending}
              onClick={() => adopt.mutate()}
            >
              审核并应用入围参数
            </Button>
          )}
        </Card>
      )}
    </Flex>
  );
}
