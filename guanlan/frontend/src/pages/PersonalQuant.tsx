import {
  Alert,
  App,
  Button,
  Card,
  Flex,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { useMutation, useQuery } from "@tanstack/react-query";
import { request } from "../api";

const pct = (v?: number | null) =>
  v == null ? "—" : (v * 100).toFixed(2) + "%";
type Sample = { day: string; actual: number; base: number; total: number };
export type PersonalResult = {
  contract?: string;
  count: number;
  test_count: number;
  start: string;
  passed: boolean;
  base: number;
  constant: number;
  error: number;
  history: Sample[];
};
type RecordRow = {
  day: string;
  item: {
    ratio: number;
    change: number;
    distance: number;
    ranks: Record<string, number>;
  };
  prediction?: { base: number; total: number; correction: number };
  realized: number;
};
type Profile = {
  models: { id: number; scope: string; through: string }[];
  latest?: {
    id: number;
    state: string;
    result: PersonalResult | null;
    error?: string;
  };
  records: RecordRow[];
  strategies: Record<
    string,
    { count: number; settled: number; mean: number; win: number }
  >;
};
/** 按版本区分历史报告中的比较基准。 */
export function PersonalReport({ data }: { data: PersonalResult }) {
  const direct = data.contract === "personal-excess-5-v2";
  const benchmark = direct ? "个股历史均值" : "固定偏差";
  return (
    <Flex vertical gap={12}>
      <Alert
        type={data.passed ? "success" : "warning"}
        message={
          data.passed
            ? direct ? "通过个股实验，可在模型管理中审核" : "历史版本，请重新训练"
            : "未稳定优于通用预测及" + benchmark
        }
        description={
          "历史样本 " +
          data.count +
          " · 自 " +
          data.start +
          " 起验证 " +
          data.test_count +
          " 个非重叠窗口"
        }
      />
      <Typography.Text>
        平均绝对误差 · 通用 {pct(data.base)} / {benchmark} {pct(data.constant)} /
        个股预测 {pct(data.error)}
      </Typography.Text>
      <Table
        rowKey="day"
        size="small"
        pagination={{ pageSize: 5 }}
        dataSource={data.history}
        columns={[
          { title: "信号日", dataIndex: "day" },
          { title: "通用预测", render: (_, x) => pct(x.base) },
          { title: "修正后", render: (_, x) => pct(x.total) },
          { title: "实际超额", render: (_, x) => pct(x.actual) },
        ]}
      />
    </Flex>
  );
}
/** 从当前证券按需申请训练。个股只读取已启用父版本的历史量价样本。 */
export function PersonalQuant({ symbol }: { symbol: string }) {
  const { message } = App.useApp();
  const profile = useQuery({
    queryKey: ["quant", "stock", symbol],
    queryFn: () => request<Profile>("quant/stocks/" + symbol),
    refetchInterval: (q) =>
      ["queued", "running"].includes(q.state.data?.latest?.state ?? "")
        ? 5000
        : false,
  });
  const submit = useMutation({
    mutationFn: () =>
      request("quant/runs", "POST", { kind: "personal", symbol }),
    onSuccess: () => profile.refetch(),
    onError: (e) => message.error(e.message),
  });
  const data = profile.data,
    market = data?.models.find((x) => x.scope === "market"),
    personal = data?.models.find((x) => x.scope === symbol),
    latest = data?.latest;
  const busy = ["queued", "running"].includes(latest?.state ?? "");
  return (
    <Flex vertical gap={12}>
      <Card
        size="small"
        loading={profile.isLoading}
        title={symbol + " · 个股量化"}
        extra={<Button onClick={() => profile.refetch()}>刷新</Button>}
      >
        <Space wrap>
          <Tag>{market ? "通用模型 #" + market.id : "无通用模型"}</Tag>
          <Tag>{personal ? "个股模型 #" + personal.id : "未启用个股模型"}</Tag>
          <Button
            type="primary"
            disabled={!market || busy}
            loading={submit.isPending}
            onClick={() => submit.mutate()}
          >
            训练个股模型
          </Button>
          <a href="#/quant">模型管理</a>
        </Space>
        <Typography.Text type="secondary">用该股历史量价训练 LightGBM，预测未来五日同池超额收益。修正值为个股预测与通用预测之差。</Typography.Text>
        {profile.error ? (
          <Alert type="error" message={profile.error.message} />
        ) : !market ? (
          <Alert
            type="info"
            message="请先在量化研究中训练并审核通用模型。建议使用至少 300 个交易日，为个股留出足够的历史量价样本。"
          />
        ) : null}
        {latest && (
          <>
            <Typography.Paragraph>
              最近任务 #{latest.id} ·{" "}
              {busy
                ? "后台处理中"
                : latest.state === "cancelled"
                  ? "已取消"
                  : (latest.error ?? "已完成")}
            </Typography.Paragraph>
            {latest.result && <PersonalReport data={latest.result} />}
          </>
        )}
      </Card>
      <Card size="small" title="策略适配度 · 每日首版候选">
        <Table
          size="small"
          pagination={false}
          rowKey="name"
          dataSource={Object.entries(data?.strategies ?? {}).map(
            ([name, x]) => ({ name, ...x }),
          )}
          columns={[
            { title: "策略", dataIndex: "name" },
            { title: "命中", dataIndex: "count" },
            { title: "已结算", dataIndex: "settled" },
            { title: "上涨比例", render: (_, x) => pct(x.win) },
            { title: "T+5 平均收益", render: (_, x) => pct(x.mean) },
          ]}
        />
      </Card>
      <Card size="small" title="股性与历史预测 · 最近 250 次候选">
        <Table<RecordRow>
          size="small"
          scroll={{ x: 800 }}
          rowKey="day"
          dataSource={data?.records}
          columns={[
            { title: "日期", dataIndex: "day" },
            { title: "涨幅", render: (_, x) => pct(x.item.change) },
            { title: "量比", render: (_, x) => x.item.ratio.toFixed(2) },
            { title: "均线偏离", render: (_, x) => pct(x.item.distance) },
            { title: "通用超额", render: (_, x) => pct(x.prediction?.base) },
            { title: "修正", render: (_, x) => pct(x.prediction?.correction) },
            {
              title: "最终超额预测",
              render: (_, x) => pct(x.prediction?.total),
            },
            { title: "实际价格收益", render: (_, x) => pct(x.realized) },
          ]}
        />
      </Card>
    </Flex>
  );
}
