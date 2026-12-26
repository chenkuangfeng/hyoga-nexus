import { ready, useCatalog } from "../collection";
import { useMemo, useState } from "react";
import {
  Button,
  Progress,
  Select,
  Space,
  Statistic,
  Switch,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import {
  HistoryOutlined,
  PlayCircleOutlined,
  SettingOutlined,
  StopOutlined,
} from "@ant-design/icons";
import {
  PageContainer,
  ProCard,
  ProTable,
  type ProColumns,
} from "@ant-design/pro-components";
import {
  ScheduleConfigModal,
  type ScheduleUpdatePayload,
} from "../components/ScheduleConfigModal";
import {
  JOB_STATE_META,
  ScheduleLogsDrawer,
  formatDuration,
  renderJobExpandedRow,
} from "../components/ScheduleLogsDrawer";
import type {
  Job,
  ScheduleConfig,
  SchedulePreviewResult,
  ScheduleTask,
  ScheduleType,
} from "../types";

interface JobsPageProps {
  schedules: ScheduleTask[];
  jobs: Job[];
  hasPools: boolean;
  busy: boolean;
  refreshing: boolean;
  read: <T = unknown>(path: string) => Promise<T | null>;
  onRefresh: () => void;
  onUpdateSchedule: (
    code: string,
    payload: Partial<ScheduleUpdatePayload>,
  ) => void;
  onPreviewSchedule: (payload: {
    schedule_type: ScheduleType;
    schedule_config: ScheduleConfig;
  }) => Promise<SchedulePreviewResult | null>;
  onRunSchedule: (code: string) => void;
  onStopSchedule: (code: string) => void;
  onCancelJob: (jobId: number) => void;
}

/**
 * 统一计划任务管理页。
 * 上半区管理各项计划调度的名称、频率配置（每日定时/固定间隔/Cron）、启停与运行状态、立即执行/停止与单任务历史日志；
 * 下半区提供全部最近执行日志与逐股明细核查。
 */
export function JobsPage({
  schedules,
  jobs,
  hasPools,
  busy,
  refreshing,
  read,
  onRefresh,
  onUpdateSchedule,
  onPreviewSchedule,
  onRunSchedule,
  onStopSchedule,
  onCancelJob,
}: JobsPageProps) {
  const { data: catalog } = useCatalog(
    schedules.some((s) => s.kind === "collection"),
  );
  const [editingTask, setEditingTask] = useState<ScheduleTask | null>(null);
  const [logTask, setLogTask] = useState<ScheduleTask | null>(null);
  const [logFilter, setLogFilter] = useState<string>("all");

  const activeCount = jobs.filter((j) =>
    ["queued", "running"].includes(j.state),
  ).length;
  const enabledCount = schedules.filter((s) => s.enabled).length;

  const scheduleNameMap = useMemo(
    () =>
      Object.fromEntries(schedules.map((s) => [s.code, s.name])) as Record<
        string,
        string
      >,
    [schedules],
  );

  const filteredJobs = useMemo(
    () =>
      logFilter === "all"
        ? jobs
        : jobs.filter(
            (j) =>
              (j.schedule_code ??
                (j.kind === "daily" ? "daily_sync" : "plan_preview")) ===
              logFilter,
          ),
    [jobs, logFilter],
  );

  const scheduleColumns: ProColumns<ScheduleTask>[] = [
    {
      title: "计划任务",
      dataIndex: "name",
      width: 240,
      render: (_, task) => (
        <div>
          <Space size={6} wrap>
            <Typography.Text strong>{task.name}</Typography.Text>
            <Tag>
              {task.kind === "collection"
                ? task.collection
                  ? task.collection.datasets.length +
                    " 项 · " +
                    task.collection.markets.join("/")
                  : "待配置"
                : task.scope
                  ? task.scope.symbols.length
                    ? `${task.scope.symbols.length} 只 · 近 ${task.scope.years} 年`
                    : "范围为空"
                  : hasPools
                    ? "沿用已有授权"
                    : "待配置范围"}
            </Tag>
            <Tag color={task.network ? "geekblue" : "default"}>
              {task.kind === "collection"
                ? (catalog?.names[task.collection?.source ?? ""] ?? "分组采集")
                : task.network
                  ? "联网采集"
                  : "本地离线"}
            </Tag>
          </Space>
          <Typography.Paragraph
            type="secondary"
            ellipsis={{ rows: 2, tooltip: task.description }}
            style={{ fontSize: 12, margin: "4px 0 0" }}
          >
            {task.collection?.datasets.join("、") || task.description}
          </Typography.Paragraph>
        </div>
      ),
    },
    {
      title: "执行频率配置",
      key: "frequency",
      width: 230,
      render: (_, task) => (
        <div>
          <Tag color="cyan" className="gl-tabular">
            {task.schedule_summary}
          </Tag>
          <div style={{ marginTop: 4 }}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {task.enabled && task.next_run_at
                ? `下次触发：${new Date(task.next_run_at).toLocaleString()}`
                : "自动调度已停用"}
            </Typography.Text>
          </div>
        </div>
      ),
    },
    {
      title: "自动调度",
      dataIndex: "enabled",
      width: 110,
      render: (_, task) => (
        <Space size={6}>
          <Switch
            size="small"
            aria-label={`切换 ${task.name} 自动调度`}
            checked={task.enabled}
            disabled={
              busy ||
              (!task.enabled &&
                task.kind === "collection" &&
                !ready(task.collection, catalog))
            }
            onChange={(checked) =>
              onUpdateSchedule(task.code, { enabled: checked })
            }
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {task.enabled ? "已启用" : "已停用"}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: "目前状态",
      key: "status",
      width: 210,
      render: (_, task) => {
        if (task.active_job) {
          const meta = JOB_STATE_META[task.active_job.state] ?? {
            text: task.active_job.state,
            color: "processing" as const,
          };
          return (
            <div>
              <Space size={6}>
                <Tag color={meta.color}>{meta.text}</Tag>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  #{task.active_job.id}
                </Typography.Text>
              </Space>
              <Progress
                percent={task.active_job.progress}
                size="small"
                status="active"
                style={{ marginTop: 2, marginBottom: 0 }}
              />
            </div>
          );
        }
        if (task.latest_job) {
          const meta = JOB_STATE_META[task.latest_job.state] ?? {
            text: task.latest_job.state,
            color: "default" as const,
          };
          return (
            <div>
              <Space size={6}>
                <Tag color="default">空闲</Tag>
                <Tag color={meta.color}>最近{meta.text}</Tag>
              </Space>
              <div style={{ marginTop: 4 }}>
                <Typography.Text
                  type="secondary"
                  className="gl-tabular"
                  style={{ fontSize: 12 }}
                >
                  {new Date(task.latest_job.created).toLocaleString()}
                </Typography.Text>
              </div>
            </div>
          );
        }
        return (
          <Space size={6}>
            <Tag color="default">空闲</Tag>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              尚未执行
            </Typography.Text>
          </Space>
        );
      },
    },
    {
      title: "操作",
      key: "actions",
      width: 260,
      align: "right",
      render: (_, task) => {
        const running = Boolean(task.active_job);
        const hasScope =
          task.kind === "collection"
            ? ready(task.collection, catalog)
            : task.scope
              ? task.scope.symbols.length > 0
              : hasPools;
        const disableRun = !hasScope || (task.kind !== "preview" && running);
        return (
          <Space size={4} wrap>
            <Tooltip
              title={
                !hasScope
                  ? task.kind === "collection"
                    ? "请检查市场、来源和接口验收状态"
                    : "请在本任务配置中设置证券范围"
                  : task.kind !== "preview" && running
                    ? "当前任务正在运行"
                    : "立即按已有范围执行一次"
              }
            >
              <Button
                type="link"
                size="small"
                icon={<PlayCircleOutlined />}
                disabled={disableRun}
                loading={busy}
                onClick={() => onRunSchedule(task.code)}
              >
                立即执行
              </Button>
            </Tooltip>
            <Button
              type="link"
              size="small"
              danger
              icon={<StopOutlined />}
              disabled={!running}
              loading={busy}
              onClick={() => onStopSchedule(task.code)}
            >
              停止
            </Button>
            <Button
              type="link"
              size="small"
              icon={<SettingOutlined />}
              onClick={() => setEditingTask(task)}
            >
              配置
            </Button>
            <Button
              type="link"
              size="small"
              icon={<HistoryOutlined />}
              onClick={() => setLogTask(task)}
            >
              历史日志
            </Button>
          </Space>
        );
      },
    },
  ];

  const logColumns: ProColumns<Job>[] = [
    {
      title: "编号",
      dataIndex: "id",
      width: 82,
      render: (_, job) => <span className="gl-tabular">{job.id}</span>,
    },
    {
      title: "所属计划",
      key: "schedule_code",
      width: 160,
      render: (_, job) => {
        const code =
          job.schedule_code ??
          (job.kind === "daily" ? "daily_sync" : "plan_preview");
        return (
          <Space size={6}>
            <span>
              {scheduleNameMap[code] ??
                (job.kind === "daily" ? "日线同步" : "计划预览")}
            </span>
          </Space>
        );
      },
    },
    {
      title: "触发方式",
      dataIndex: "trigger_type",
      width: 102,
      render: (_, job) => (
        <Tag color={job.trigger_type === "scheduled" ? "cyan" : "default"}>
          {job.trigger_type === "scheduled" ? "定时调度" : "立即执行"}
        </Tag>
      ),
    },
    {
      title: "提交时间",
      dataIndex: "created",
      width: 185,
      render: (_, job) => (
        <span className="gl-tabular">
          {new Date(job.created).toLocaleString()}
        </span>
      ),
    },
    {
      title: "耗时",
      key: "duration",
      width: 80,
      render: (_, job) => (
        <span className="gl-tabular">
          {formatDuration(job.created, job.finished_at)}
        </span>
      ),
    },
    {
      title: "状态",
      dataIndex: "state",
      width: 100,
      render: (_, job) => {
        const meta = JOB_STATE_META[job.state] ?? {
          text: job.state,
          color: "default" as const,
        };
        return <Tag color={meta.color}>{meta.text}</Tag>;
      },
    },
    {
      title: "进度",
      dataIndex: "progress",
      width: 145,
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
      width: 90,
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
      title="计划任务与执行日志"
      subTitle="统一管理各项数据采集与预览任务的调度频率（每日定时 / 固定间隔 / Cron）、启停状态、手动触发、中止运行及历史执行日志。"
      tags={
        activeCount > 0 ? (
          <Tag color="processing">{activeCount} 个任务执行或排队中</Tag>
        ) : undefined
      }
    >
      <div className="gl-stats-grid">
        <ProCard bordered>
          <Statistic
            title="已注册计划任务"
            value={schedules.length}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="已启用定时调度"
            value={enabledCount}
            suffix={`/ ${schedules.length}`}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="当前排队 / 运行中"
            value={activeCount}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="最近执行日志"
            value={jobs.length}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
      </div>

      <Space direction="vertical" size={16} style={{ width: "100%" }}>
        <ProTable<ScheduleTask>
          headerTitle="计划调度管理"
          rowKey="code"
          search={false}
          pagination={false}
          loading={refreshing}
          dataSource={schedules}
          columns={scheduleColumns}
          scroll={{ x: 960 }}
          options={{
            reload: onRefresh,
            density: true,
            setting: true,
          }}
          locale={{ emptyText: "暂无已注册的计划任务" }}
        />

        <ProTable<Job>
          headerTitle="最近执行日志"
          rowKey="id"
          search={false}
          loading={refreshing}
          dataSource={filteredJobs}
          columns={logColumns}
          scroll={{ x: 820 }}
          pagination={{ pageSize: 10, showSizeChanger: false }}
          toolBarRender={() => [
            <Select
              key="filter"
              aria-label="按计划任务筛选日志"
              size="small"
              style={{ width: 170 }}
              value={logFilter}
              onChange={setLogFilter}
              options={[
                { label: "全部计划任务", value: "all" },
                ...schedules.map((s) => ({ label: s.name, value: s.code })),
              ]}
            />,
          ]}
          options={{
            reload: onRefresh,
            density: true,
            setting: true,
          }}
          expandable={{
            rowExpandable: (job) => Boolean(job.result?.length || job.error),
            expandedRowRender: renderJobExpandedRow,
          }}
          locale={{ emptyText: "暂无执行日志" }}
        />
      </Space>

      <ScheduleConfigModal
        task={editingTask}
        busy={busy}
        onCancel={() => setEditingTask(null)}
        onPreview={onPreviewSchedule}
        onSave={(code, payload) => {
          onUpdateSchedule(code, payload);
          setEditingTask(null);
        }}
      />

      <ScheduleLogsDrawer
        task={logTask}
        busy={busy}
        read={read}
        onClose={() => setLogTask(null)}
        onCancelJob={onCancelJob}
      />
    </PageContainer>
  );
}
