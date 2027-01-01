import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Flex,
  Select,
  Table,
  Tag,
  Typography,
  Empty,
} from "antd";
import { useState } from "react";
import { request } from "../../api";
import { poolLabel } from "./UniverseFields";
import type { Dataset } from "./Datasets";

export type Source = {
  key: string;
  source: string;
  label: string;
  table: string;
  rule: string;
};
type Match = {
  valid: number;
  samples: { symbol: string; date: string; value: string | null }[];
};
type Report = {
  sources: (Source & { users: string[] })[];
  latest: null | {
    id: number;
    state: string;
    error?: string;
    inputs?: Record<string, Match>;
    start_day: string;
    end_day: string;
    total: number;
  };
};
/** 预览使用原任务队列。切换版本时隔离结果，历史报告没有输入统计时提示重新检查。 */
export function DatasetCoverage({
  items,
  refresh,
}: {
  items: Dataset[];
  refresh: () => void;
}) {
  const [selected, set] = useState<number>();
  const item = items.find((x) => x.id === selected) ?? items[0];
  if (!item) return <Empty description="请先新建数据集版本" />;
  return (
    <Flex vertical gap={12}>
      <Select
        aria-label="检查数据集版本"
        showSearch
        optionFilterProp="label"
        value={item.id}
        onChange={set}
        options={items.map((x) => ({
          label: x.name + " #" + x.id,
          value: x.id,
        }))}
      />
      <Details key={item.id} item={item} refresh={refresh} />
    </Flex>
  );
}
function Details({ item, refresh }: { item: Dataset; refresh: () => void }) {
  const path = "quant/datasets/" + item.id;
  const [sending, send] = useState(false),
    [error, fail] = useState("");
  const query = useQuery({
    queryKey: ["dataset-inputs", item.id, item.preview_id, item.preview_state],
    queryFn: () => request<Report>(path + "/coverage"),
    refetchInterval: (q) =>
      ["queued", "running"].includes(q.state.data?.latest?.state ?? "")
        ? 2500
        : false,
  });
  const job = query.data?.latest;
  const busy = ["queued", "running"].includes(job?.state ?? "");
  async function check() {
    send(true);
    fail("");
    try {
      await request(path + "/preview", "POST");
      await query.refetch();
      refresh();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      send(false);
    }
  }
  const pool = item.body.pool;
  const extra = {
    index: "public_index_stock_cons_weight_csindex",
    industry: "public_ths_industry_members",
    concept: "public_ths_concept_members",
    dragon: "lhb_event",
    watch: "watchlist_item",
    symbols: "指定代码",
    all: "",
  }[pool?.scope ?? "all"];
  return (
    <>
      <Flex align="center" justify="space-between" gap={8} wrap>
        <Typography.Text>
          股票池 · {poolLabel(pool)} {extra}　基础依赖 ·
          交易日历、证券基本信息、交易状态、日线行情
        </Typography.Text>
        <Button loading={sending || busy} onClick={check}>
          {busy ? "检查中" : "检查数据覆盖"}
        </Button>
      </Flex>
      {(error || query.error) && (
        <Alert
          type="error"
          message={error || query.error?.message}
          action={
            <Button
              onClick={() => {
                fail("");
                query.refetch();
              }}
            >
              刷新
            </Button>
          }
        />
      )}
      {job?.error && <Alert type="error" message={job.error} />}
      <Typography.Text type="secondary">
        {busy
          ? "正在预览 #" + job?.id
          : job?.inputs
            ? "预览 #" +
              job.id +
              " · " +
              job.start_day +
              " 至 " +
              job.end_day +
              " · " +
              job.total +
              " 条入池观测"
            : "暂无输入统计，请检查数据覆盖"}
        。按训练段填充前有效值统计，展开查看关联因子与末三条匹配。窗口因子的最终可用率见预览报告。
      </Typography.Text>
      <Table
        size="small"
        rowKey="key"
        loading={query.isLoading}
        dataSource={query.data?.sources ?? []}
        pagination={false}
        scroll={{ x: 780 }}
        expandable={{
          expandedRowRender: (r) => (
            <Flex vertical gap={6} style={{ overflowWrap: "anywhere" }}>
              <span>
                {r.table} · {r.users.join("、")}
              </span>
              {job?.inputs?.[r.key]?.samples.map((s) => (
                <span key={s.symbol + s.date}>
                  {s.date}　{s.symbol}　{s.value ?? "缺失"}
                </span>
              ))}
            </Flex>
          ),
        }}
        columns={[
          { title: "数据来源", dataIndex: "source" },
          { title: "检查项", render: (_, r) => r.label + " · " + r.key },
          { title: "匹配规则", dataIndex: "rule" },
          {
            title: "有效 / 总数",
            align: "right",
            render: (_, r) => {
              const m = job?.inputs?.[r.key];
              return m ? m.valid + " / " + job?.total : "—";
            },
          },
          {
            title: "覆盖率",
            align: "right",
            render: (_, r) => {
              const m = job?.inputs?.[r.key];
              return m && job?.total ? (
                <Tag
                  color={
                    m.valid === job.total ? "green" : m.valid ? "orange" : "red"
                  }
                >
                  {((100 * m.valid) / job.total).toFixed(2)}%{" "}
                  {m.valid < job.total ? "有缺失" : ""}
                </Tag>
              ) : (
                "—"
              );
            },
          },
        ]}
      />
    </>
  );
}
