import { datasetLabel } from "../collection";
import { useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Drawer,
  List,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { request } from "../api";

interface CoverageRow {
  market: string;
  symbol: string;
  records: number;
  open_days?: number;
  closed_days?: number;
  unknown_days?: number;
  missing_ranges?: [string, string][];
  first: string | null;
  last: string | null;
  sources: string[] | null;
}

function CalendarCoverage({ row }: { row: CoverageRow }) {
  if (!row.missing_ranges) return "—";
  return (
    <>
      <div>
        开市 {row.open_days} 天 · 休市 {row.closed_days} 天
      </div>
      {row.missing_ranges.length ? (
        <details>
          <summary
            style={{ cursor: "pointer" }}
            aria-label={row.market + " 日历缺口"}
          >
            未知 {row.unknown_days} 天 · {row.missing_ranges.length} 段
          </summary>
          <ul style={{ paddingLeft: 18, maxHeight: 180, overflowY: "auto" }}>
            {row.missing_ranges.map(([start, end]) => (
              <li key={start}>
                {start === end ? start : start + " 至 " + end}
              </li>
            ))}
          </ul>
        </details>
      ) : (
        <Typography.Text type="success">区间完整</Typography.Text>
      )}
    </>
  );
}

interface Report {
  rows: CoverageRow[];
  total: number;
  lower: string;
  upper: string;
  failures: { provider: string; count: number }[];
  source_status?: {
    provider: string;
    name: string;
    attempts: number;
    failures: number;
    latest: { finished_at: string; error: string | null } | null;
    retry_at: string | null;
  }[];
  gaps: null | {
    missing: string[];
    unknown: number;
    open_days: number;
    can_repair: boolean;
  };
}

/** 按当前浏览条件查询实收范围，仅在用户确认后派发单日补采。 */
export function CoverageDrawer({
  dataset,
  filters,
  close,
}: {
  dataset: string;
  filters: string;
  close: () => void;
}) {
  const [selected, select] = useState("");
  const [page, setPage] = useState(1);
  const params = new URLSearchParams(filters);
  params.set("page", String(selected ? 1 : page));
  if (selected) params.set("symbol", selected);
  const symbol = (params.get("symbol") || "").trim().toUpperCase();
  const report = useQuery({
    queryKey: ["collection", "coverage", dataset, params.toString()],
    queryFn: () =>
      request<Report>(
        "datasets/" + encodeURIComponent(dataset) + "/coverage?" + params,
      ),
  });
  const refreshButton = useRef<HTMLButtonElement>(null);
  const repair = useMutation({
    // 确认弹层关闭后原按钮会禁用，将焦点留在抽屉内，便于继续键盘操作。
    onSettled: () => {
      refreshButton.current?.focus({ preventScroll: true });
    },
    mutationFn: (day: string) =>
      request<{ id: number }>(
        "market/" + encodeURIComponent(symbol) + "/repair/" + day + "/run",
        "POST",
      ),
  });
  const data = report.data;
  const gaps = data?.gaps;
  return (
    <Drawer
      open
      title={datasetLabel(dataset) + " · 数据覆盖"}
      width="min(760px, 100vw)"
      onClose={close}
      extra={
        <Button
          ref={refreshButton}
          loading={report.isFetching}
          onClick={() => {
            repair.reset();
            void report.refetch();
          }}
        >
          刷新覆盖
        </Button>
      }
    >
      <Space direction="vertical" size={16} style={{ width: "100%" }}>
        {report.isError && (
          <Alert showIcon type="error" message="覆盖查询失败，请刷新重试" />
        )}
        {selected && (
          <Button
            onClick={() => {
              select("");
              repair.reset();
            }}
          >
            返回覆盖列表
          </Button>
        )}
        {data?.lower && (
          <Typography.Text type="secondary">
            查询区间　{data.lower} 至 {data.upper} · 按实际入库记录统计
          </Typography.Text>
        )}
        {data && (
          <Space wrap>
            <Typography.Text>
              所属任务组近 20 次执行的来源失败次数
            </Typography.Text>
            {data.failures.length ? (
              data.failures.map((f) => (
                <Tag key={f.provider} color="orange">
                  {f.provider} · {f.count} 次
                </Tag>
              ))
            ) : (
              <Tag>无失败记录</Tag>
            )}
          </Space>
        )}
        {!!data?.source_status?.length && (
          <List
            size="small"
            header="来源尝试 · 仅反映任务记录，冷却由各任务共享"
            dataSource={data.source_status}
            renderItem={(source) => (
              <List.Item>
                <Space wrap>
                  <strong>{source.name}</strong>
                  {source.latest ? (
                    <>
                      <span>
                        尝试 {source.attempts} 次，失败 {source.failures} 次
                      </span>
                      <Typography.Text type="secondary">
                        最近任务{" "}
                        {new Date(source.latest.finished_at).toLocaleString(
                          "zh-CN",
                        )}
                      </Typography.Text>
                      <Tag color={source.latest.error ? "orange" : "default"}>
                        {source.latest.error ?? "未报错"}
                      </Tag>
                    </>
                  ) : (
                    <Tag>暂无尝试记录</Tag>
                  )}
                  {source.retry_at && (
                    <Tag color="red">
                      冷却至 {new Date(source.retry_at).toLocaleString("zh-CN")}
                    </Tag>
                  )}
                </Space>
              </List.Item>
            )}
          />
        )}
        <Table<CoverageRow>
          size="small"
          loading={report.isFetching}
          dataSource={data?.rows || []}
          rowKey={(r) => r.market + ":" + r.symbol}
          scroll={{ x: 610 }}
          locale={{ emptyText: "当前范围没有可展示的覆盖记录" }}
          pagination={{
            current: selected ? 1 : page,
            pageSize: 50,
            total: data?.total ?? 0,
            showSizeChanger: false,
            hideOnSinglePage: true,
            onChange: setPage,
          }}
          columns={[
            { title: "市场", dataIndex: "market" },
            {
              title: dataset === "日历" ? "自然日覆盖" : "证券",
              render: (_, row) =>
                dataset === "日历" ? (
                  <CalendarCoverage row={row} />
                ) : (
                  row.symbol || "市场公共"
                ),
            },
            { title: "实收条数", dataIndex: "records", align: "right" },
            { title: "首日", dataIndex: "first", render: (v) => v ?? "—" },
            { title: "末日", dataIndex: "last", render: (v) => v ?? "—" },
            { title: "来源", render: (_, r) => r.sources?.join("、") || "—" },
            ...(dataset === "日线" && !symbol
              ? [
                  {
                    title: "核对",
                    render: (_: unknown, r: CoverageRow) => (
                      <Button
                        type="link"
                        size="small"
                        onClick={() => select(r.symbol)}
                      >
                        查看缺口
                      </Button>
                    ),
                  },
                ]
              : []),
          ]}
        />
        {gaps && (
          <>
            <Alert
              showIcon
              type={gaps.unknown || gaps.missing.length ? "warning" : "info"}
              message={
                symbol +
                " · 已知开市 " +
                gaps.open_days +
                " 天 · 疑似缺口 " +
                gaps.missing.length +
                " 天"
              }
              description={
                "缺少日历依据 " +
                gaps.unknown +
                " 天。仅核对截至上海时间 18 时已收盘的开市日，排除已知停牌和挂牌范围外日期。资料不全时请先核实。"
              }
            />
            {repair.isError && (
              <Alert type="error" showIcon message={repair.error.message} />
            )}
            {repair.data && (
              <Alert
                type="success"
                showIcon
                message={"补采任务 #" + repair.data.id + " 已提交"}
                description="请在任务中心查看执行结果，完成后刷新覆盖。"
              />
            )}
            {gaps.missing.length > 0 && (
              <List
                dataSource={gaps.missing}
                pagination={{
                  pageSize: 10,
                  hideOnSinglePage: true,
                  showSizeChanger: false,
                }}
                renderItem={(day) => (
                  <List.Item>
                    <Typography.Text>{day}</Typography.Text>
                    {gaps.can_repair ? (
                      <Popconfirm
                        title={"补采 " + symbol + " 在 " + day + " 的日线？"}
                        description="沿用行情计划的来源和限速，仅请求这一天。"
                        okText="确认补采"
                        cancelText="取消"
                        onConfirm={() => repair.mutate(day)}
                      >
                        <Button
                          disabled={
                            repair.isPending ||
                            (repair.isSuccess && repair.variables === day)
                          }
                          size="small"
                        >
                          补采
                        </Button>
                      </Popconfirm>
                    ) : (
                      <Tag>请通过 CSV 补录</Tag>
                    )}
                  </List.Item>
                )}
              />
            )}
          </>
        )}
      </Space>
    </Drawer>
  );
}
