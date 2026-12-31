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
  InputNumber,
  Modal,
  Radio,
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

const operations = {
  incremental: [
    "增量更新",
    "按水位更新新增数据。实时快照重新观测，首次采集可能需要建立历史基线。",
  ],
  history: [
    "历史补齐",
    "按已配置年限查缺，跳过无法回放的快照和字典。全市场优先处理收盘日。",
  ],
  resume: [
    "断点续采",
    "继续最近一次被停止或租约耗尽的计划，沿用原截止日和范围。配置或名单变化后请重新执行。",
  ],
  force: [
    "强制刷新",
    "忽略已有覆盖，按所选项目的配置年限重新请求或重算。全市场刷新可能耗时较长并消耗接口额度。",
  ],
} as const;
type Mode = keyof typeof operations;

/** 只发送当前选择，不在切换计划时复用上一次的强刷范围。 */
function RunPlan({
  row,
  busy,
  close,
  submit,
}: {
  row: Item;
  busy: boolean;
  close: () => void;
  submit: (data: unknown) => void;
}) {
  const [mode, setMode] = useState<Mode>("incremental");
  const [datasets, select] = useState<string[]>([]);
  const [revisions, revise] = useState<Record<string, number>>(
    row.clock?.revisions ?? {},
  );
  const scope = datasets.length ? datasets : row.selected;
  return (
    <Modal
      open
      title={row.name + " · 执行计划"}
      onCancel={close}
      confirmLoading={busy}
      okText={operations[mode][0]}
      okButtonProps={{
        danger: mode === "force",
        disabled: mode === "force" && !datasets.length,
      }}
      onOk={() =>
        submit({
          mode,
          datasets: mode === "resume" ? [] : datasets,
          revisions:
            mode === "incremental"
              ? Object.fromEntries(
                  Object.entries(revisions).filter(
                    ([d, n]) => scope.includes(d) && n > 0,
                  ),
                )
              : {},
        })
      }
    >
      <Flex vertical gap={16}>
        <Radio.Group
          value={mode}
          onChange={(e) => {
            setMode(e.target.value);
            select([]);
          }}
        >
          {Object.entries(operations).map(([key, [label]]) => (
            <Radio.Button key={key} value={key}>
              {label}
            </Radio.Button>
          ))}
        </Radio.Group>
        <Alert
          type={mode === "force" ? "warning" : "info"}
          showIcon
          message={operations[mode][1]}
        />
        {mode !== "resume" && (
          <Select
            aria-label="执行数据集"
            mode="multiple"
            allowClear
            value={datasets}
            onChange={select}
            placeholder={
              mode === "force"
                ? "请选择需要强制刷新的数据集"
                : "全部已选数据集 · 可指定部分项目"
            }
            options={row.selected.map((value) => ({
              value,
              label: datasetLabel(value),
            }))}
          />
        )}
        {mode === "incremental" && (
          <details>
            <summary>本次修订回看天数（沿用计划，未设为 0）</summary>
            <Typography.Text type="secondary">
              仅适用于支持日期区间的项目，最多 366 天。
            </Typography.Text>
            <div style={{ maxHeight: 240, overflowY: "auto" }}>
              {scope.map((d) => (
                <Flex key={d} justify="space-between" align="center">
                  {datasetLabel(d)}
                  <InputNumber
                    aria-label={d + "回看天数"}
                    min={0}
                    max={366}
                    precision={0}
                    value={revisions[d] ?? 0}
                    onChange={(v) => revise({ ...revisions, [d]: v ?? 0 })}
                  />
                </Flex>
              ))}
            </div>
          </details>
        )}
      </Flex>
    </Modal>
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
  const studies = useQuery({
    queryKey: ["dragon", "plans"],
    queryFn: () => request<Research>("dragon/plans"),
    refetchInterval: 30000,
  });
  const [execution, execute] = useState<Item>();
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
      if (action === "run") execute(undefined);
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
                    onClick={() => (r.study ? act(r, "run") : execute(r))}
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
                    onClick={() => inspect(r.clock!)}
                  >
                    检查数据
                  </Button>
                )}
              </Space>
            ),
          },
        ]}
      />
      {execution && (
        <RunPlan
          row={execution}
          busy={pending === execution.code}
          close={() => execute(undefined)}
          submit={(data) => act(execution, "run", data)}
        />
      )}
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
        {current?.study && view?.action !== "配置" && (
          <Space direction="vertical" style={{ width: "100%" }}>
            {logs(current).length
              ? logs(current).map((l) => (
                  <div key={l.market + l.slot}>
                    {l.slot} · {l.market} · {l.state} · {l.detail}
                  </div>
                ))
              : "暂无执行日志"}
          </Space>
        )}
      </Drawer>
    </>
  );
}
