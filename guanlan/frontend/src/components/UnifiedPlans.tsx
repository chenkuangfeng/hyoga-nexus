import { frequencyLabel } from "./PlanTiming";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ProTable } from "@ant-design/pro-components";
import {
  Alert,
  App,
  Button,
  Drawer,
  Popconfirm,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import { JobProgress } from "./JobProgress";
import { request } from "../api";
import { type Catalog, datasetLabel } from "../collection";
import { type ScheduleTask } from "../types";
import { Configure, type Item, type Clock } from "./ScheduleConfigDrawer";
const labels: Record<string, string> = {
  queued: "排队中",
  running: "运行中",
  succeeded: "已完成",
  failed: "失败",
  partial: "部分完成",
  cancelled: "已停止",
};
const time = (value?: string) =>
  value
    ? new Date(value).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
      })
    : "";
/** 六个采集计划共用配置、诊断和日志入口。 */
export function UnifiedPlans({
  tasks,
  catalog,
  refresh,
  inspect,
  history,
}: {
  tasks: ScheduleTask[];
  catalog?: Catalog | null;
  refresh: () => void;
  inspect: (clock: Clock) => void;
  history: (task: Clock) => void;
}) {
  const { message } = App.useApp();
  const clocks = useQuery({
    queryKey: ["collection", "plans"],
    queryFn: () => request<Clock[]>("plans"),
    refetchInterval: (q) =>
      q.state.data?.some((c) => c.active.length) ? 3500 : 30000,
  });
  const [pending, setPending] = useState("");
  const [view, show] = useState<{
    code: string;
    enable?: boolean;
  }>();
  const items: Item[] = (clocks.data ?? []).map((clock) => {
    const matching = tasks.filter((t) => clock.owners[t.code]);
    const selected = matching.flatMap(
      (t) =>
        t.collection?.datasets.filter((d) =>
          clock.owners[t.code].includes(d),
        ) ?? [],
    );
    return {
      code: clock.code,
      name: clock.name,
      clock,
      tasks: matching,
      selected: [...new Set(selected)],
    };
  });
  const current = items.find((r) => r.code === view?.code);
  function inherited(row: Item) {
    return row.tasks.filter(
      (t) =>
        t.enabled &&
        t.collection?.datasets.some((ds) =>
          row.clock.owners[t.code].includes(ds),
        ),
    );
  }
  async function act(row: Item, action: string, data?: unknown) {
    setPending(row.code);
    try {
      const path = "plans/" + row.code;
      if (action.startsWith("jobs/")) {
        await request(action, "POST");
        message.success("已停止当前数据集");
        refresh();
        await clocks.refetch();
        return;
      }
      const res = await request(
        action ? path + "/" + action : path,
        action ? "POST" : "PUT",
        data,
      );
      if (!res) throw new Error("请重新登录");
      message.success(
        action === "stop"
          ? "已停止"
          : action
            ? "已提交采集任务"
            : "计划已保存",
      );
      if (!action) show(undefined);
      refresh();
      await clocks.refetch();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setPending("");
    }
  }
  function toggle(row: Item, enabled: boolean) {
    const p = row.clock;
    void act(row, "", {
      revision: p.revision,
      schedule_type: p.schedule_type,
      config: p.config,
      enabled,
    });
  }
  const failure = clocks.isError && (
    <Alert
      type="error"
      message={
        clocks.data
          ? "刷新失败，当前显示 " +
            new Date(clocks.dataUpdatedAt).toLocaleString("zh-CN") +
            " 读取的计划"
          : "读取计划失败"
      }
      description={clocks.error.message}
      action={
        <Button
          loading={clocks.isFetching}
          onClick={() => {
            void clocks.refetch();
          }}
        >
          重试
        </Button>
      }
    />
  );
  if (failure && !clocks.data) return failure;
  return (
    <>
      {failure}
      <ProTable<Item>
        cardProps={false}
        size="small"
        headerTitle="计划调度管理"
        tooltip="手动和定时执行按首尾增量采集，名录每日刷新，实时快照每次刷新。内部缺口由质量检查定位。"
        rowKey="code"
        expandable={{
          rowExpandable: (r) => r.selected.length > 0,
          expandedRowRender: (r) => (
            <Table
              size="small"
              pagination={false}
              rowKey="dataset"
              dataSource={r.selected.map((dataset) => ({
                dataset,
                active: r.clock.active.find((a) =>
                  a.datasets?.includes(dataset),
                ),
              }))}
              columns={[
                { title: "数据集", render: (_, v) => datasetLabel(v.dataset) },
                {
                  title: "状态",
                  render: (_, v) =>
                    v.active ? labels[v.active.state] : "未运行",
                },
                {
                  title: "进度",
                  render: (_, v) => (v.active ? v.active.progress + "%" : "—"),
                },
                {
                  title: "操作",
                  render: (_, v) =>
                    v.active ? (
                      <Button
                        size="small"
                        danger
                        disabled={
                          v.active.datasets?.length !== 1 || pending === r.code
                        }
                        onClick={() =>
                          act(r, "jobs/" + v.active!.id + "/cancel")
                        }
                      >
                        停止采集
                      </Button>
                    ) : (
                      <Space size={4}>
                      <Button
                        size="small"
                        disabled={pending === r.code}
                        onClick={() =>
                          act(r, "run?dataset=" + encodeURIComponent(v.dataset))
                        }
                      >
                        启动采集
                      </Button>
                      <Popconfirm
                        title={`强制刷新「${datasetLabel(v.dataset)}」？`}
                        description="将忽略进度并重新获取计划范围内的数据，可能产生大量请求。"
                        onConfirm={() => act(r, "run", { mode: "force", datasets: [v.dataset] })}
                      >
                        <Button size="small" type="link" disabled={pending === r.code}>强制刷新</Button>
                      </Popconfirm>
                      </Space>
                    ),
                },
              ]}
            />
          ),
        }}
        search={false}
        pagination={false}
        dataSource={items}
        loading={clocks.isLoading}
        scroll={{ x: 1000 }}
        options={{
          reload: () => {
            refresh();
            void clocks.refetch();
          },
        }}
        columns={[
          {
            title: "计划任务",
            width: 265,
            render: (_, r) => (
              <>
                <Typography.Text strong>{r.name}</Typography.Text>{" "}
                <Tag color="blue">
                  {!r.clock.managed && !r.selected.length
                    ? "默认全选"
                    : r.selected.length + " 项"}
                </Tag>
                <Typography.Paragraph
                  type="secondary"
                  style={{ margin: 0, fontSize: 12 }}
                  ellipsis={{ rows: 2, tooltip: true }}
                >
                  {r.selected.map(datasetLabel).join("、") ||
                    (r.clock.managed
                      ? "尚未选择数据集"
                      : "配置时预选全部可用项，保存后生效")}
                </Typography.Paragraph>
              </>
            ),
          },
          {
            title: "执行频率配置",
            width: 200,
            render: (_, r) => (
              <>
                {!r.clock.managed && inherited(r).length ? (
                  <>
                    <Tag color="gold">沿用原频率</Tag>
                    {[
                      ...new Set(inherited(r).map((t) => t.schedule_summary)),
                    ].join("、")}
                  </>
                ) : (
                  <>
                    <Tag color="cyan">{frequencyLabel(r.clock)}</Tag>
                    <div>
                      {r.clock.next_run_at &&
                        "下次 " + time(r.clock.next_run_at)}
                    </div>
                  </>
                )}
              </>
            ),
          },
          {
            title: "自动调度",
            width: 105,
            render: (_, r) => {
              const enabled = r.clock.managed
                ? r.clock.enabled
                : !!inherited(r).length;
              return (
                <Switch
                  aria-label={r.name + "自动调度"}
                  checked={enabled}
                  loading={pending === r.code}
                  disabled={!!r.clock.managed && !r.selected.length}
                  onChange={(v) => {
                    if (v && !r.clock.managed)
                      show({ code: r.code, enable: true });
                    else toggle(r, v);
                  }}
                />
              );
            },
          },
          {
            title: "目前状态",
            width: 146,
            render: (_, r) => {
              const active = r.clock.active ?? [];
              const recent = r.clock.last;
              const job = r.tasks
                .map((t) => t.active_job)
                .find((j) => j && active.some((a) => a.id === j.id));
              if (active.length === 1 && job)
                return (
                  <>
                    <Tag color="processing">运行中</Tag>
                    <JobProgress job={job} compact />
                  </>
                );
              if (active.length)
                return (
                  <Tag color="processing">
                    运行中 · {active.length} 项 ·{" "}
                    {Math.floor(
                      active.reduce((sum, j) => sum + j.progress, 0) /
                        active.length,
                    )}
                    %
                  </Tag>
                );
              return (
                <>
                  {recent
                    ? (labels[recent.state] ?? recent.state)
                    : r.selected.length
                      ? "等待执行"
                      : "待配置"}
                  <div>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {time(recent?.created)}
                    </Typography.Text>
                  </div>
                </>
              );
            },
          },
          {
            title: "操作",
            width: 305,
            render: (_, r) => (
              <Space size={0} wrap>
                {r.clock.active.some((a) => a.plan_code === r.code) ? (
                  <Popconfirm
                    title="停止该计划的全部在途任务？"
                    onConfirm={() => act(r, "stop")}
                  >
                    <Button size="small" type="link" danger>
                      停止
                    </Button>
                  </Popconfirm>
                ) : (
                  <Button
                    type="link"
                    size="small"
                    disabled={!r.selected.length}
                    loading={pending === r.code}
                    onClick={() => act(r, "run")}
                  >
                    立即执行
                  </Button>
                )}
                <Button
                  type="link"
                  size="small"
                  onClick={() => show({ code: r.code })}
                >
                  配置
                </Button>
                <Button
                  type="link"
                  size="small"
                  onClick={() => history(r.clock)}
                >
                  历史日志
                </Button>
                <Button
                  type="link"
                  size="small"
                  onClick={() => inspect(r.clock)}
                >
                  检查数据
                </Button>
              </Space>
            ),
          },
        ]}
      />
      <Drawer
        title={"配置 · " + current?.name}
        width="min(960px,100vw)"
        open={!!current}
        onClose={() => show(undefined)}
        destroyOnClose
      >
        {current && catalog && (
          <Configure
            key={current.code}
            row={current}
            enable={!!view?.enable}
            catalog={catalog}
            pending={pending === current.code}
            save={(v) => act(current, "", v)}
          />
        )}
      </Drawer>
    </>
  );
}
