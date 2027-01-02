import { useMutation, useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Flex, Input, Table, Typography } from "antd";
import { useState } from "react";
import { request } from "../../api";

type Run = {
  id: number;
  mode: string;
  state: string;
  started_at: string;
  processed: number;
  total: number;
  changed: boolean;
  cancelled: boolean;
  error: string;
  rule_version: string;
  report?: {
    reused: number;
    problems: number;
    added: number | null;
    resolved: number | null;
    invalid: number;
    progress_issues?: number;
  };
};
type Issue = {
  symbol: string;
  field: string;
  first_day: string;
  last_day: string;
  count: number;
  state: string;
};
const states: Record<string, string> = {
  running: "检查中",
  done: "已发布",
  cancelled: "已取消",
  failed: "失败",
};

/** 只轮询已启动的检查；异常按历史批次读取，跳转后展示当前数据。 */
export function QualityRuns({
  jump,
}: {
  jump: (field: string, symbol: string) => void;
}) {
  const [selected, set] = useState<number>();
  const runs = useQuery({
    queryKey: ["quality-runs"],
    queryFn: () => request<Run[]>("monitor/runs"),
    refetchInterval: (q) =>
      q.state.data?.some((r) => r.state === "running") ? 2500 : false,
  });
  const cancel = useMutation({
    mutationFn: (id: number) =>
      request("monitor/runs/" + id + "/cancel", "POST"),
    onSettled: () => runs.refetch(),
  });
  const latest = runs.data?.find((r) => r.report);
  const id = selected ?? latest?.id;
  return (
    <Flex vertical gap={12}>
      {cancel.isError && <Alert type="error" message={cancel.error.message} />}
      {runs.isError && <Alert type="error" message={runs.error.message} />}
      {latest && (latest.changed || latest.id !== runs.data?.[0].id) && (
        <Alert
          type="warning"
          message={
            "上次发布 #" +
            latest.id +
            "，数据有变动或新检查尚未成功。请按需复检。"
          }
        />
      )}
      <Card
        title="最近 30 次检查"
        extra={<Button onClick={() => runs.refetch()}>刷新</Button>}
      >
        <Table<Run>
          size="small"
          loading={runs.isLoading}
          rowKey="id"
          dataSource={runs.data ?? []}
          scroll={{ x: 830 }}
          pagination={{ pageSize: 5 }}
          columns={[
            {
              title: "批次",
              render: (_, r) =>
                "#" +
                r.id +
                " · " +
                (r.mode === "full" ? "全量" : "增量") +
                " · " +
                r.rule_version,
            },
            {
              title: "启动时间",
              render: (_, r) =>
                new Date(r.started_at).toLocaleString("zh-CN", {
                  timeZone: "Asia/Shanghai",
                }),
            },
            { title: "状态", render: (_, r) => r.error || states[r.state] },
            {
              title: "复查 / 复用证券",
              render: (_, r) =>
                r.processed + "/" + r.total + " · " + (r.report?.reused ?? "—"),
            },
            { title: "进度异常项", render: (_, r) => r.report?.progress_issues ?? "—" },
            { title: "来源缺项行", render: (_, r) => r.report?.invalid ?? "—" },
            {
              title: "个股异常项（新增 / 消除）",
              render: (_, r) =>
                r.report
                  ? r.report.problems +
                    "（" +
                    (r.report.added ?? "—") +
                    " / " +
                    (r.report.resolved ?? "—") +
                    "）"
                  : "—",
            },
            {
              title: "操作",
              render: (_, r) =>
                r.report ? (
                  <Button type="link" onClick={() => set(r.id)}>
                    查看
                  </Button>
                ) : r.state === "running" ? (
                  <Button
                    disabled={r.cancelled || cancel.isPending}
                    onClick={() => cancel.mutate(r.id)}
                  >
                    {r.cancelled ? "取消中" : "取消"}
                  </Button>
                ) : null,
            },
          ]}
        />
        <Typography.Text type="secondary">
          增量检查仍核对全部来源。范围或规则变更时重新检查所有证券。异常项按证券、字段及状态计数。
        </Typography.Text>
      </Card>
      {id && <Details key={id} id={id} open={(s) => jump("", s)} />}
    </Flex>
  );
}

function Details({ id, open }: { id: number; open: (s: string) => void }) {
  const [page, move] = useState(1),
    [symbol, stock] = useState(""),
    [field, filter] = useState("");
  const query = useQuery({
    queryKey: ["run-issues", id, page, symbol, field],
    queryFn: () =>
      request<{ total: number; rows: Issue[] }>(
        "monitor/runs/" +
          id +
          "/issues?" +
          new URLSearchParams({ page: String(page), symbol, field }),
      ),
  });
  return (
    <Card title={"异常区间 #" + id}>
      <Flex gap={8} wrap>
        <Input.Search
          style={{ width: 220 }}
          placeholder="完整代码，如 SH.600004"
          allowClear
          onSearch={(s) => {
            stock(s.trim());
            move(1);
          }}
        />
        <Input.Search
          style={{ width: 220 }}
          placeholder="字段全称，如 日线"
          allowClear
          onSearch={(s) => {
            filter(s.trim());
            move(1);
          }}
        />
      </Flex>
      {query.isError && <Alert type="error" message={query.error.message} />}
      <Table<Issue>
        size="small"
        rowKey={(r) => JSON.stringify(r)}
        loading={query.isFetching}
        dataSource={query.data?.rows}
        scroll={{ x: 620 }}
        pagination={{
          current: page,
          total: query.data?.total,
          pageSize: 50,
          showSizeChanger: false,
          onChange: move,
        }}
        columns={[
          { title: "证券", dataIndex: "symbol" },
          { title: "字段", dataIndex: "field" },
          { title: "状态", dataIndex: "state" },
          {
            title: "起止日期",
            render: (_, r) => r.first_day + " 至 " + r.last_day,
          },
          { title: "天数", dataIndex: "count" },
          {
            title: "操作",
            render: (_, r) => (
              <Button type="link" onClick={() => open(r.symbol)}>
                查看当前数据
              </Button>
            ),
          },
        ]}
      />
    </Card>
  );
}
