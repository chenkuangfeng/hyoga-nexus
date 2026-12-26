import { Button, Progress, Space, Tag, Typography } from "antd";
import { StopOutlined } from "@ant-design/icons";
import {
  PageContainer,
  ProTable,
  type ProColumns,
} from "@ant-design/pro-components";
import { providerName } from "../providers";
import type { Job } from "../types";

const STATE_LABELS: Record<
  string,
  { text: string; color: "processing" | "success" | "error" | "warning" | "default" }
> = {
  queued: { text: "排队中", color: "default" },
  running: { text: "运行中", color: "processing" },
  succeeded: { text: "已完成", color: "success" },
  failed: { text: "失败", color: "error" },
  partial: { text: "部分完成", color: "warning" },
  cancelled: { text: "已取消", color: "default" },
};

const ITEM_ERROR_LABELS: Record<string, string> = {
  rate_limited: "请求受限",
  network_error: "网络异常",
  scope_changed: "清单已变化",
  no_data: "该区间未返回数据",
};

interface JobsPageProps {
  jobs: Job[];
  busy: boolean;
  refreshing: boolean;
  onRefresh: () => void;
  onCancelJob: (jobId: number) => void;
}

/**
 * 计划任务与日线同步队列监控页。
 * 支持展开核对冻结输入、各证券尝试的数据源入口与实际新增/修订记录数。
 */
export function JobsPage({
  jobs,
  busy,
  refreshing,
  onRefresh,
  onCancelJob,
}: JobsPageProps) {
  const activeCount = jobs.filter((j) =>
    ["queued", "running"].includes(j.state),
  ).length;

  const columns: ProColumns<Job>[] = [
    {
      title: "编号",
      dataIndex: "id",
      width: 88,
      render: (_, job) => <span className="gl-tabular">{job.id}</span>,
    },
    {
      title: "类型",
      dataIndex: "kind",
      width: 120,
      render: (_, job) => (
        <Tag color={job.kind === "daily" ? "geekblue" : "default"}>
          {job.kind === "daily" ? "日线同步" : "计划预览"}
        </Tag>
      ),
    },
    {
      title: "提交时间",
      dataIndex: "created",
      width: 190,
      render: (_, job) => (
        <span className="gl-tabular">
          {new Date(job.created).toLocaleString()}
        </span>
      ),
    },
    {
      title: "状态",
      dataIndex: "state",
      width: 110,
      render: (_, job) => {
        const meta = STATE_LABELS[job.state] ?? {
          text: job.state,
          color: "default" as const,
        };
        return <Tag color={meta.color}>{meta.text}</Tag>;
      },
    },
    {
      title: "进度",
      dataIndex: "progress",
      width: 170,
      render: (_, job) => (
        <Progress
          percent={job.progress}
          size="small"
          status={
            job.state === "failed"
              ? "exception"
              : job.state === "succeeded"
                ? "success"
                : ["queued", "running"].includes(job.state)
                  ? "active"
                  : "normal"
          }
        />
      ),
    },
    {
      title: "操作",
      key: "actions",
      width: 100,
      align: "right",
      render: (_, job) =>
        ["queued", "running"].includes(job.state) ? (
          <Button
            size="small"
            danger
            icon={<StopOutlined />}
            loading={busy}
            onClick={() => onCancelJob(job.id)}
          >
            取消
          </Button>
        ) : null,
    },
  ];

  return (
    <PageContainer
      title="采集计划与同步任务"
      subTitle="显示最近 30 次任务；点击左侧展开图标可核查提交时合并的证券窗口、尝试入口及错误说明。"
      tags={
        activeCount > 0 ? (
          <Tag color="processing">{activeCount} 个任务执行或排队中</Tag>
        ) : undefined
      }
    >
      <ProTable<Job>
        headerTitle="任务队列记录"
        rowKey="id"
        search={false}
        loading={refreshing}
        dataSource={jobs}
        columns={columns}
        scroll={{ x: 640 }}
        pagination={{ pageSize: 10, showSizeChanger: false }}
        options={{
          reload: onRefresh,
          density: true,
          setting: true,
        }}
        expandable={{
          rowExpandable: (job) => Boolean(job.result?.length || job.error),
          expandedRowRender: (job) =>
            job.result?.length ? (
              <Space
                direction="vertical"
                size={6}
                style={{ width: "100%", padding: "4px 0" }}
              >
                {job.result.map((item) => {
                  const attemptsText = item.attempts?.length
                    ? [
                        ...new Set(
                          item.attempts.map(
                            (a) =>
                              providerName(a.provider) +
                              (a.error ? `（${a.error}）` : ""),
                          ),
                        ),
                      ].join("、")
                    : "";
                  const errText = item.error
                    ? ITEM_ERROR_LABELS[item.error] ?? item.error
                    : "";
                  return (
                    <div key={item.symbol} className="gl-job-detail-row">
                      <Typography.Text strong>{item.symbol}</Typography.Text>
                      <span> · {item.years} 年日线</span>
                      {item.written != null && (
                        <span> · 新增或修订 {item.written} 条</span>
                      )}
                      {attemptsText && (
                        <Typography.Text type="secondary">
                          {" "}
                          · {attemptsText}
                        </Typography.Text>
                      )}
                      {errText && (
                        <Tag color="warning" style={{ marginLeft: 8 }}>
                          {errText}
                        </Tag>
                      )}
                    </div>
                  );
                })}
              </Space>
            ) : (
              <Typography.Text type="danger">{job.error}</Typography.Text>
            ),
        }}
      />
    </PageContainer>
  );
}
