import { JobPoller, JobProgress } from "../components/JobProgress";
import { SourceManager } from "../components/SourceManager";
import { hasExecutableTarget, ready, useCatalog } from "../collection";
import { useMemo, useState } from "react";
import {
  Button,
  Drawer,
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
  ScheduleConfigDrawer,
  type ScheduleUpdatePayload,
} from "../components/ScheduleConfigDrawer";
import {
  JOB_STATE_META,
  ScheduleLogsDrawer,
  formatDuration,
  renderJobExpandedRow,
} from "../components/ScheduleLogsDrawer";
import type {
  Job,
  JobBrief,
  ScheduleConfig,
  SchedulePreviewResult,
  ScheduleTask,
  ScheduleType,
} from "../types";

interface JobsPageProps {
  schedules: ScheduleTask[];
  jobs: Job[];
  watchSymbols: string[];
  busy: boolean;
  pendingPath?: string;
  read: <T = unknown>(path: string) => Promise<T | null>;
  onRefresh: () => void;
  onGoToWatchlist: () => void;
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
  watchSymbols,
  busy,
  pendingPath,
  read,
  onRefresh,
  onGoToWatchlist,
  onUpdateSchedule,
  onPreviewSchedule,
  onRunSchedule,
  onStopSchedule,
  onCancelJob,
}: JobsPageProps) {
  const { data: catalog } = useCatalog(
    schedules.some((s) => s.kind === "collection"),
  );
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [editingTask, setEditingTask] = useState<ScheduleTask | null>(null);
  const [logTask, setLogTask] = useState<ScheduleTask | null>(null);
  const [logFilter, setLogFilter] = useState<string>("all");

  // 最近日志只有 30 条，长任务还可能仅出现在计划的 active_job 中。
  const active = new Map<number, JobBrief>();
  for (const task of schedules) {
    if (task.active_job) active.set(task.active_job.id, task.active_job);
  }
  for (const job of jobs) {
    if (["queued", "running"].includes(job.state)) active.set(job.id, job);
  }
  const activeCount = active.size;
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
              j.schedule_code ===
              logFilter,
          ),
    [jobs, logFilter],
  );

  // 混合计划同时展示两种范围，公共任务无需读取自选数量。
  const scopeLabel = (task: ScheduleTask) => {
    const plan = task.collection;
    if (!plan) return "待配置";
    if (plan.source === "csv") return "本地 CSV";
    const count = plan.datasets.filter((ds) => catalog?.public.includes(ds)).length;
    const scopes = [];
    if (count) scopes.push("全市场");
    if (count < plan.datasets.length) {
      scopes.push(plan.symbols?.length ? `指定 ${plan.symbols.length} 只` : `自选 ${watchSymbols.length} 只`);
    }
    return `${plan.datasets.length} 项 · ${scopes.join(" + ")} · 近 ${plan.years} 年`;
  };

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
              {scopeLabel(task)}
            </Tag>
            <Tag color={task.network ? "geekblue" : "default"}>
              {catalog?.names[task.collection?.source ?? ""] ?? "分组采集"}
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
              <JobProgress job={task.active_job} compact />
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
        const isSupported = ready(task.collection, catalog);
        const hasTargets = hasExecutableTarget(
          task.collection,
          catalog,
          watchSymbols,
        );
        const disableRun = !isSupported || !hasTargets || running;
        return (
          <Space size={4} wrap>
            <Tooltip
              title={
                !isSupported
                  ? "请选择当前来源支持的数据集"
                  : !hasTargets
                    ? "请先在「我的分析 → 我的自选」添加对应市场的股票"
                    : running
                      ? "当前任务正在运行"
                      : "按配置的采集范围执行一次"
              }
            >
              <Button
                type="link"
                size="small"
                icon={<PlayCircleOutlined />}
                disabled={busy || disableRun}
                loading={pendingPath === `schedules/${task.code}/run`}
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
              disabled={busy || !running}
              loading={pendingPath === `schedules/${task.code}/stop`}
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
        if (job.stock_symbol) return `单股采集 · ${job.stock_symbol}`;
        const code = job.schedule_code ?? "";
        return (
          <Space size={6}>
            <span>
              {job.kind === "daily" ? "历史日线" : job.kind === "preview" ? "历史预览" : scheduleNameMap[code] ?? code}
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
        <JobProgress job={job} />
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
            disabled={busy}
            loading={pendingPath === `jobs/${job.id}/cancel`}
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
      extra={[<Button key="sources" onClick={() => setSourcesOpen(true)}>来源管理</Button>]}
      subTitle="管理各组采集计划的调度频率和启停状态，可手动运行、停止任务或查看历史日志。"
      tags={
        activeCount > 0 ? (
          <Tag color="processing">{activeCount} 个任务执行或排队中</Tag>
        ) : undefined
      }
    >
      {Array.from(active.values(), (job) => <JobPoller key={job.id} job={job} />)}
      <Drawer title="来源管理" width="min(680px, 100vw)" open={sourcesOpen} onClose={() => setSourcesOpen(false)}>
        {sourcesOpen && <SourceManager names={catalog?.names} />}
      </Drawer>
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

      <ScheduleConfigDrawer
        task={editingTask}
        watchSymbols={watchSymbols}
        busy={busy}
        onCancel={() => setEditingTask(null)}
        onGoToWatchlist={onGoToWatchlist}
        onPreview={onPreviewSchedule}
        onSave={(code, payload) => {
          onUpdateSchedule(code, payload);
          setEditingTask(null);
        }}
      />

      <ScheduleLogsDrawer
        task={schedules.find((task) => task.code === logTask?.code) ?? null}
        pendingPath={pendingPath}
        read={read}
        onClose={() => setLogTask(null)}
        onCancelJob={onCancelJob}
      />
    </PageContainer>
  );
}
