import {ResearchPlans,scopes as ruleLabels} from "../components/PlanRules";
import { ScheduleDiagnostics } from "../components/ScheduleDiagnostics";
import { Collapse, Popconfirm } from "antd";
import { JobPoller, JobProgress } from "../components/JobProgress";
import { SourceManager } from "../components/SourceManager";
import { datasetLabel, hasExecutableTarget, ready, useCatalog } from "../collection";
import { useMemo, useState } from "react";
import {
  Button,
  Drawer,
  Select,
  Space,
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
  ProTable,
  type ProColumns,
} from "@ant-design/pro-components";
import {
  ScheduleConfigDrawer,
  type ScheduleUpdatePayload,
} from "../components/ScheduleConfigDrawer";
import {
  JOB_STATE_META,
  JobLogStatus,
  ScheduleLogsDrawer,
  formatDuration,
  hasJobDetails,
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
  logsOnly: boolean;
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
  onRunSchedule: (code: string, initialize?: boolean) => void;
  onStopSchedule: (code: string) => void;
  onCancelJob: (jobId: number) => void;
}

/** 计划任务与任务中心共用进度轮询，每个页签只呈现对应表格。 */
export function JobsPage({
  logsOnly,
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
  const [inspecting, setInspecting] = useState("");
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
    if (task.code === "quotes" && plan?.exchanges) return plan.exchanges.join(" / ") + " · 最新报价";
    if (plan?.all_members) return "成员按全部本地目录采集";
    if (plan?.exchanges) return `${plan.exchanges.join(" / ")} · 近 ${plan.years} 年`;
    if (!plan) return "待配置";
    if (plan.source === "csv") return "本地 CSV";
    if (plan.rules && Object.keys(plan.rules).length) {
      const labels = plan.datasets.map(ds => catalog?.public.includes(ds)
        ? "公共数据" : ruleLabels[plan.rules?.[ds]?.scope ?? "inherit"]);
      return "分项配置 · " + [...new Set(labels)].join(" / ");
    }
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
            {task.collection?.datasets.map(datasetLabel).join("、") || task.description}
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
              {task.outcome && (() => {
                const {ok, empty, failed, pending} = task.outcome;
                const total = ok + empty + failed + pending;
                return total > 0 && <Tooltip title="本次执行按数据集统计，成功包含已覆盖项，部分失败按失败计">
                  <div style={{fontSize: 12, marginTop: 5}}>
                    成功 {ok}/{total} · 失败 {failed} · 无数据 {empty} · {Math.round(ok*100/total)}%
                  </div>
                </Tooltip>;
              })()}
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
        const hasTargets = task.code === "quotes" || task.code === "universe" || hasExecutableTarget(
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
                {task.code === "universe" ? "更新当日" : "立即执行"}
              </Button>
            </Tooltip>
            <Button type="link" size="small" onClick={() => setInspecting(task.code)}>采集诊断</Button>
            {task.code === "universe" && <Popconfirm title={`按名录补齐近 ${task.collection?.years ?? 5} 年行情？`}
              description="将逐股联网，可能耗时较长。停止后再次初始化可继续补齐。"
              okText="开始补齐" cancelText="取消" onConfirm={()=>onRunSchedule(task.code,true)}>
              <Button type="link" size="small" disabled={busy || disableRun}>初始化 / 续采</Button>
            </Popconfirm>}
            <Button
              type="link"
              size="small"
              danger
              icon={<StopOutlined />}
              disabled={busy || !running}
              loading={pendingPath === `schedules/${task.code}/stop`}
              onClick={() => onStopSchedule(task.code)}
            >
              {task.code === "universe" ? "暂停" : "停止"}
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
        if (job.watchlist_refresh) return "自选行情刷新";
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
      width: 200,
      render: (_, job) => <JobLogStatus job={job} />,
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
      title={logsOnly ? "任务中心" : "计划任务"}
      extra={logsOnly ? undefined : [<Button key="sources" onClick={() => setSourcesOpen(true)}>来源管理</Button>]}
    >
      {Array.from(active.values(), (job) => <JobPoller key={job.id} job={job} />)}
      <Drawer title="来源管理" width="min(680px, 100vw)" open={sourcesOpen} onClose={() => setSourcesOpen(false)}>
        {sourcesOpen && <SourceManager names={catalog?.names} />}
      </Drawer>
      {!logsOnly ? (
        <Space direction="vertical" style={{ width: "100%" }} size="middle">
          {[
            {
              name: "基础与行情",
              groups: [
                ["基础数据", "reference"],
                ["实时行情", "quotes", "realtime"],
                ["行情与技术指标", "universe", "prices"],
              ],
            },
            {
              name: "研究数据",
              groups: [
                ["资金与榜单", "flows"],
                ["基本面与事件", "reports", "events", "media"],
                ["宏观与板块", "macro", "boards"],
                ["基金与跨市场", "funds", "cross"],
              ],
            },
          ].map((section) => (
            <div key={section.name}>
              <Typography.Title level={5}>{section.name}</Typography.Title>
              <Collapse
                items={section.groups.map(([title, ...codes]) => {
                  const rows = schedules.filter((t) => codes.includes(t.code));
                  return {
                    key: title,
                    label: (
                      <Space wrap>
                        <strong>{title}</strong>
                        <Tag>
                          {rows.filter((r) => r.enabled).length} / {rows.length} 启用
                        </Tag>
                        <Typography.Text type="secondary">
                          {rows.map((r) => r.name).join(" · ")}
                        </Typography.Text>
                        {rows.some((r) => r.active_job) && (
                          <Tag color="processing">执行中</Tag>
                        )}
                      </Space>
                    ),
                    children: (
                      <ProTable<ScheduleTask>
                        headerTitle={title}
                        rowKey="code"
                        search={false}
                        pagination={false}
                        dataSource={rows}
                        columns={scheduleColumns}
                        scroll={{ x: 960 }}
                        options={{
                          reload: onRefresh,
                          density: true,
                          setting: true,
                        }}
                        locale={{ emptyText: "暂无已注册的计划任务" }}
                      />
                    ),
                  };
                })}
              />
            </div>
          ))}
          <Typography.Title level={5}>智能分析</Typography.Title>
          <ResearchPlans />
        </Space>
      ) : (
        <ProTable<Job>
          headerTitle="最近执行日志"
          rowKey="id"
          search={false}
          dataSource={filteredJobs}
          columns={logColumns}
          scroll={{ x: 960 }}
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
            rowExpandable: hasJobDetails,
            expandedRowRender: renderJobExpandedRow,
          }}
          locale={{ emptyText: "暂无执行日志" }}
        />
      )}

      {inspecting && <ScheduleDiagnostics
        key={inspecting}
        task={schedules.find(t=>t.code===inspecting)}
        names={catalog?.names ?? {}}
        onRefresh={onRefresh}
        onClose={()=>setInspecting("")}
      />}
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
