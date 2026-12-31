import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Drawer,
  Flex,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { useState } from "react";
import { queryClient, request } from "../api";
import { datasetLabel } from "../collection";
import type { Clock } from "./ScheduleConfigDrawer";
import { ITEM_ERROR_LABELS } from "./ScheduleLogsDrawer";
import { statuses } from "./SourceManager";

const labels = {
  ok: ["成功", "success"],
  covered: ["已覆盖", "blue"],
  pending: ["未执行", "default"],
  empty: ["无数据", "gold"],
  failed: ["失败", "error"],
  no_target: ["无匹配对象", "default"],
};
type Row = {
  scope: string;
  owner: string;
  wide: boolean;
  base: number | null;
  dataset: string;
  status: keyof typeof labels;
  last_success: string | null;
  sources: string[];
  success: number;
  skipped: number;
  failed: number;
  empty: number;
  received: number;
  errors: Record<string, number>;
};
type Report = {
  limits?: {
    day: string | null;
    up: number;
    down: number;
    total: number;
    known: number;
  } | null;
  snapshot: Record<string, unknown>;
  active: boolean;
  retryable: boolean;
  error: string | null;
  rows: Row[];
};

/** 查询仅在打开抽屉后执行。探测使用供应商固定样本，重试范围由服务器重新计算。 */
export function ScheduleDiagnostics({
  task,
  names,
  onRefresh,
  onClose,
}: {
  task: Clock;
  names: Record<string, string>;
  onRefresh: () => void;
  onClose: () => void;
}) {
  const { message } = App.useApp();
  const [health, setHealth] = useState<Record<string, string>>({});
  const path = "plans/" + task.code + "/diagnostics";
  const report = useQuery({
    queryKey: ["diagnostics", task.code, task.revision],
    queryFn: () => request<Report>(path),
    staleTime: 0,
  });
  const data = report.data;
  const sources = Array.from(
    new Set(data?.rows.flatMap((r) => r.sources) ?? []),
  ).filter((s) => s !== "local" && s !== "csv");
  const probe = useMutation({
    mutationFn: async () => {
      for (const source of sources) {
        try {
          const result = await request<{ status: string; dataset: string }>(
            "research/probe/" + source,
            "POST",
          );
          if (result)
            setHealth((h) => ({
              ...h,
              [source]:
                datasetLabel(result.dataset) +
                " · " +
                (statuses[result.status] ?? result.status),
            }));
        } catch (e) {
          setHealth((h) => ({
            ...h,
            [source]: e instanceof Error ? e.message : "检测异常",
          }));
        }
      }
    },
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: ["collection", "research"] }),
  });
  const run = useMutation({
    mutationFn: (query: string) =>
      request<{ ids: number[] }>(path + "?" + query, "POST", data?.snapshot),
    onSuccess: (result) => {
      if (result) {
        message.success("已提交任务 #" + result.ids.join("、#"));
        onRefresh();
        onClose();
      }
    },
    onError: (e: Error) => {
      message.error(e.message);
      void report.refetch();
    },
  });
  const busy =
    run.isPending || !!data?.active || report.isFetching || probe.isPending;
  const retryable =
    data?.retryable && data.rows.some((r) => r.failed + r.empty > 0);
  return (
    <Drawer
      title={task.name + " · 检查数据"}
      open
      onClose={onClose}
      width="min(960px, 100vw)"
    >
      <Flex vertical gap={16}>
        <Flex wrap gap={8} align="center">
          <Button
            onClick={() => {
              setHealth({});
              probe.mutate();
            }}
            loading={probe.isPending}
            disabled={busy || !sources.length}
          >
            检测数据源
          </Button>
          <Popconfirm
            title="重试最近任务的失败项？来源已确认无记录的项目会跳过。"
            description="按当前授权重新核对对象和时间范围。"
            disabled={busy || !retryable}
            onConfirm={() => run.mutate("retry=true")}
          >
            <Button type="primary" disabled={busy || !retryable}>
              仅重试失败项
            </Button>
          </Popconfirm>
          <Button
            type="text"
            loading={report.isFetching}
            onClick={() => void report.refetch()}
          >
            刷新
          </Button>
        </Flex>
        <Typography.Text type="secondary">
          来源检测使用固定公开样本。最近成功记录取近 30
          次已结束任务中该数据集成功收到数据的时间。
        </Typography.Text>
        {Object.keys(health).length > 0 && (
          <Space wrap>
            {Object.entries(health).map(([s, status]) => (
              <Tag key={s}>
                {names[s] ?? s} · {status}
              </Tag>
            ))}
          </Space>
        )}
        {report.isError && (
          <Alert type="error" message={report.error.message} />
        )}
        {data?.error && (
          <Alert
            type="warning"
            message={ITEM_ERROR_LABELS[data.error] ?? data.error}
          />
        )}
        {data?.active && (
          <Alert
            type="info"
            message="有任务正在执行，以下展示上一次已结束的任务。"
          />
        )}
        {data?.limits && (
          <Alert
            type="info"
            message={
              data.limits.day && data.limits.known
                ? `${data.limits.day} 本地收盘涨停 ${data.limits.up} 只，跌停 ${data.limits.down} 只。可核验 ${data.limits.known}/${data.limits.total} 只，仅供参考，不计入六类池覆盖。`
                : "本地缺少可匹配的开市日、日线或有效涨跌停价，暂无法核验收盘涨跌停。"
            }
          />
        )}
        <Table<Row>
          rowKey="dataset"
          size="small"
          pagination={false}
          scroll={{ x: 800 }}
          locale={{ emptyText: "本计划尚未配置数据集" }}
          dataSource={data?.rows}
          loading={report.isLoading}
          columns={[
            {
              title: "数据集",
              render: (_, r) => (
                <>
                  <strong>{datasetLabel(r.dataset)}</strong>
                  <div>
                    <Typography.Text type="secondary">
                      {r.sources.map((s) => names[s] ?? s).join(" / ")}
                    </Typography.Text>
                  </div>
                </>
              ),
            },
            { title: "配置范围", dataIndex: "scope", width: 220 },
            {
              title: "执行状态",
              render: (_, r) => (
                <>
                  {r.base && <div>任务 #{r.base}</div>}
                  <Tag color={labels[r.status][1]}>{labels[r.status][0]}</Tag>
                  {Object.entries(r.errors).map(([key, count]) => (
                    <div key={key}>
                      {ITEM_ERROR_LABELS[key] ?? key} × {count}
                    </div>
                  ))}
                </>
              ),
            },
            {
              title: "执行覆盖",
              render: (_, r) => {
                const ok = r.success + r.skipped,
                  total = ok + r.failed + r.empty;
                return total ? (
                  <span>
                    {ok}/{total} · {Math.round((ok / total) * 100)}%
                  </span>
                ) : (
                  "—"
                );
              },
            },
            { title: "接收行", dataIndex: "received", align: "right" },
            {
              title: "最近成功",
              render: (_, r) =>
                r.last_success
                  ? new Date(r.last_success).toLocaleString("zh-CN")
                  : "—",
            },
            {
              title: "操作",
              render: (_, r) => (
                <Popconfirm
                  title={"补齐" + datasetLabel(r.dataset) + "？"}
                  description={
                    r.scope +
                    "。" +
                    (r.wide ? "将采集所选交易所全部股票，可能耗时较长。" : "") +
                    "按当前配置补缺或刷新快照。"
                  }
                  disabled={busy || !r.sources.length}
                  onConfirm={() =>
                    run.mutate(
                      "fill=" +
                        encodeURIComponent(r.dataset) +
                        "&owner=" +
                        r.owner,
                    )
                  }
                >
                  <Button
                    type="link"
                    size="small"
                    disabled={busy || !r.sources.length}
                  >
                    补齐缺失数据
                  </Button>
                </Popconfirm>
              ),
            },
          ]}
        />
        <Typography.Text type="secondary">
          执行覆盖按成功和已覆盖的执行项计算。历史股日及字段缺口请查看数据监控。无匹配对象时请检查自选证券、市场和来源。
        </Typography.Text>
      </Flex>
    </Drawer>
  );
}
