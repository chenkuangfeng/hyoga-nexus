import { frequencyLabel } from "./PlanTiming";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ProTable } from "@ant-design/pro-components";
import {
  Alert,
  App,
  Button,
  Checkbox,
  Drawer,
  Flex,
  Input,
  Popconfirm,
  Select,
  Space,
  Switch,
  Tag,
  Typography,
} from "antd";
import { JobProgress } from "./JobProgress";
import { request } from "../api";
import { type Catalog, datasetLabel } from "../collection";
import { type ScheduleTask } from "../types";
import {
  Configure,
  type Item,
  type Research,
  type Study,
  type Clock,
} from "./ScheduleConfigDrawer";
const labels: Record<string, string> = {
  queued: "排队中",
  running: "运行中",
  succeeded: "已完成",
  failed: "失败",
  partial: "部分完成",
  cancelled: "已停止",
};
const days = Array.from("一二三四五六日", (d, value) => ({
  value,
  label: "周" + d,
}));
const time = (value?: string) =>
  value
    ? new Date(value).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
      })
    : "";
export const studyName = (code: string) =>
  code === "daily" ? "龙虎榜每日研究" : "龙虎榜模型评估";

function StudySettings({
  plan,
  groups,
  save,
}: {
  plan: Study;
  groups: Research["groups"];
  save: (data: unknown) => void;
}) {
  const [o, set] = useState(plan.options);
  return (
    <Space direction="vertical" size="large">
      {plan.code === "daily" ? (
        <>
          <strong>交易日固定 18:00 发布每日精选，收盘后核对到期收益</strong>
          <Checkbox
            checked={o.auction}
            onChange={(e) => set({ ...o, auction: e.target.checked })}
          >
            09:25 竞价回填
          </Checkbox>
          <Checkbox
            checked={o.supplement}
            onChange={(e) => set({ ...o, supplement: e.target.checked })}
          >
            18:15 发布补充版
          </Checkbox>
        </>
      ) : (
        <>
          <Space>
            每周
            <Select
              aria-label="评估星期"
              value={o.weekday}
              options={days}
              onChange={(weekday) => set({ ...o, weekday })}
            />
            <Input
              type="time"
              aria-label="评估时间"
              value={o.at}
              onChange={(e) => set({ ...o, at: e.target.value })}
            />
          </Space>
          <Space>
            {[5, 6].map((weekday) => (
              <Button
                key={weekday}
                onClick={() => set({ ...o, weekday, at: "02:00" })}
              >
                {days[weekday].label} 02:00
              </Button>
            ))}
          </Space>
          <Space>
            消融因子组
            <Select
              style={{ minWidth: 190 }}
              value={o.omit}
              options={Object.entries(groups).map(([value, label]) => ({
                value,
                label,
              }))}
              onChange={(omit) => set({ ...o, omit })}
            />
          </Space>
          <Typography.Text type="secondary">
            按最近收盘交易日进行滚动验证，结果在因子实验室查看。
          </Typography.Text>
        </>
      )}
      <Button
        type="primary"
        onClick={() => save({ ...o, enabled: plan.enabled })}
      >
        保存配置
      </Button>
    </Space>
  );
}

/** 六个统一时钟与两项研究共用计划操作表。历史执行器仅用于查看日志、诊断和恢复。 */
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
  inspect: (code: string) => void;
  history: (task: Clock) => void;
}) {
  const { message } = App.useApp();
  const clocks = useQuery({
    queryKey: ["collection", "plans"],
    queryFn: () => request<Clock[]>("plans"),
    refetchInterval: (q) =>
      q.state.data?.some((c) => c.active.length) ? 3500 : 30000,
  });
  const studies = useQuery({
    queryKey: ["dragon", "plans"],
    queryFn: () => request<Research>("dragon/plans"),
    refetchInterval: 30000,
  });
  const [pending, setPending] = useState("");
  const [view, show] = useState<{
    code: string;
    action: string;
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
  for (const study of studies.data?.plans ?? [])
    items.push({
      code: study.code,
      name: studyName(study.code),
      study,
      tasks: [],
      selected: [],
    });
  const current = items.find((r) => r.code === view?.code);
  const logs = (row: Item) =>
    studies.data?.logs.filter((l) => l.code === row.code) ?? [];
  function inherited(row: Item) {
    return row.tasks.filter(
      (t) =>
        t.enabled &&
        t.collection?.datasets.some((ds) =>
          row.clock?.owners[t.code].includes(ds),
        ),
    );
  }
  async function act(row: Item, action: string, data?: unknown) {
    setPending(row.code);
    try {
      const path = (row.study ? "dragon/" : "") + "plans/" + row.code;
      const res = await request(
        action ? path + "/" + action : path,
        action ? "POST" : "PUT",
        data,
      );
      if (!res) throw new Error("请重新登录");
      message.success(
        action === "run" && row.study
          ? "研究检查结束，请查看运行日志"
          : action === "stop"
            ? "已停止"
            : action
              ? "已提交"
              : "计划已保存",
      );
      if (!action) show(undefined);
      refresh();
      await Promise.all([clocks.refetch(), studies.refetch()]);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setPending("");
    }
  }
  function toggle(row: Item, enabled: boolean) {
    const p = row.clock;
    void act(
      row,
      "",
      p
        ? {
            revision: p.revision,
            schedule_type: p.schedule_type,
            config: p.config,
            enabled,
          }
        : { ...row.study?.options, enabled },
    );
  }
  if (clocks.isError || studies.isError)
    return (
      <Alert
        type="error"
        message="读取计划失败，请检查服务与数据库迁移版本"
        action={
          <Button
            onClick={() => {
              void clocks.refetch();
              void studies.refetch();
            }}
          >
            重试
          </Button>
        }
      />
    );
  return (
    <>
      <ProTable<Item>
        headerTitle="计划调度管理"
        rowKey="code"
        search={false}
        pagination={false}
        dataSource={items}
        loading={clocks.isLoading || studies.isLoading}
        scroll={{ x: 1000 }}
        options={{
          reload: () => {
            refresh();
            void clocks.refetch();
            void studies.refetch();
          },
        }}
        columns={[
          {
            title: "计划任务",
            width: 265,
            render: (_, r) => (
              <>
                <Typography.Text strong>{r.name}</Typography.Text>{" "}
                <Tag color={r.study ? "purple" : "blue"}>
                  {r.study
                    ? "智能分析"
                    : r.clock && !r.clock.managed && !r.selected.length
                      ? "默认全选"
                      : r.selected.length + " 项"}
                </Tag>
                <Typography.Paragraph
                  type="secondary"
                  style={{ margin: 0, fontSize: 12 }}
                  ellipsis={{ rows: 2, tooltip: true }}
                >
                  {r.study
                    ? r.code === "daily"
                      ? "每日预测、竞价回填与收益验证"
                      : "滚动验证、因子消融与模型对比"
                    : r.selected.map(datasetLabel).join("、") ||
                      (r.clock?.managed
                        ? "尚未选择数据集"
                        : "配置时预选全部可用项，保存后生效")}
                </Typography.Paragraph>
              </>
            ),
          },
          {
            title: "执行频率配置",
            width: 200,
            render: (_, r) =>
              r.clock ? (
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
              ) : r.code === "daily" ? (
                "交易日 18:00" + (r.study?.options.supplement ? " / 18:15" : "")
              ) : (
                "每周" +
                "一二三四五六日"[r.study?.options.weekday ?? 5] +
                " " +
                r.study?.options.at
              ),
          },
          {
            title: "自动调度",
            width: 105,
            render: (_, r) => {
              const enabled = r.clock
                ? r.clock.managed
                  ? r.clock.enabled
                  : !!inherited(r).length
                : !!r.study?.enabled;
              return (
                <Switch
                  aria-label={r.name + "自动调度"}
                  checked={enabled}
                  loading={pending === r.code}
                  disabled={!!r.clock?.managed && !r.selected.length}
                  onChange={(v) => {
                    if (v && r.clock && !r.clock.managed)
                      show({ code: r.code, action: "配置", enable: true });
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
              const active = r.clock?.active ?? [];
              const recent = r.clock?.last;
              const log = logs(r)[0];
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
                    : (log?.state ??
                      (r.selected.length || r.study ? "等待执行" : "待配置"))}
                  <div>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {time(recent?.created) || log?.slot}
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
                {r.clock?.active.some((a) => a.plan_code === r.code) ? (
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
                    disabled={!!r.clock && !r.selected.length}
                    loading={pending === r.code}
                    onClick={() => act(r, "run")}
                  >
                    立即执行
                  </Button>
                )}
                <Button
                  type="link"
                  size="small"
                  onClick={() => show({ code: r.code, action: "配置" })}
                >
                  配置
                </Button>
                <Button
                  type="link"
                  size="small"
                  onClick={() =>
                    r.clock
                      ? history(r.clock)
                      : show({ code: r.code, action: "历史日志" })
                  }
                >
                  历史日志
                </Button>
                {r.study ? (
                  <Button
                    type="link"
                    size="small"
                    href={
                      r.code === "daily" ? "#/hot-money" : "#/hot-money/lab"
                    }
                  >
                    查看研究
                  </Button>
                ) : (
                  <Button
                    type="link"
                    size="small"
                    onClick={() =>
                      r.tasks.length === 1
                        ? inspect(r.tasks[0].code)
                        : show({ code: r.code, action: "检查数据" })
                    }
                  >
                    检查数据
                  </Button>
                )}
                {r.code === "close" &&
                  r.tasks.some(
                    (t) => t.code === "universe" && t.collection,
                  ) && (
                    <Popconfirm
                      title="按已授权交易所补齐全市场历史，可能耗时较长。确定继续？"
                      onConfirm={() => act(r, "run?initialize=true")}
                    >
                      <Button size="small" type="link">
                        初始化 / 续采
                      </Button>
                    </Popconfirm>
                  )}
              </Space>
            ),
          },
        ]}
      />
      <Drawer
        title={view?.action + " · " + current?.name}
        width={
          current?.clock && view?.action === "配置"
            ? "min(960px,100vw)"
            : "min(620px,100vw)"
        }
        open={!!current}
        onClose={() => show(undefined)}
        destroyOnClose
      >
        {current &&
          view?.action === "配置" &&
          (current.clock ? (
            catalog && (
              <Configure
                key={current.code}
                row={current}
                enable={!!view?.enable}
                catalog={catalog}
                pending={pending === current.code}
                save={(v) => act(current, "", v)}
              />
            )
          ) : (
            <StudySettings
              key={current.code}
              plan={current.study!}
              groups={studies.data?.groups ?? {}}
              save={(v) => act(current, "", v)}
            />
          ))}
        {current && view?.action !== "配置" && (
          <Space direction="vertical" style={{ width: "100%" }}>
            {current.study
              ? logs(current).length
                ? logs(current).map((l) => (
                    <div key={l.market + l.slot}>
                      {l.slot} · {l.market} · {l.state} · {l.detail}
                    </div>
                  ))
                : "暂无执行日志"
              : current.tasks.map((t) => (
                  <Flex key={t.code} justify="space-between" align="center">
                    <div>
                      {t.name}
                      <div>
                        <Typography.Text type="secondary">
                          {t.collection?.datasets
                            .filter((ds) =>
                              current.clock!.owners[t.code].includes(ds),
                            )
                            .join("、") || "暂无已选项目"}
                        </Typography.Text>
                      </div>
                    </div>
                    <Button
                      onClick={() => {
                        show(undefined);
                        inspect(t.code);
                      }}
                    >
                      {view?.action}
                    </Button>
                  </Flex>
                ))}
          </Space>
        )}
      </Drawer>
    </>
  );
}
