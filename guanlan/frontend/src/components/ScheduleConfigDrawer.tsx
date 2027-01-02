import { BoardTargets } from "./BoardTargets";
import { PlanTiming } from "./PlanTiming";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Checkbox,
  Flex,
  Input,
  InputNumber,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import { request } from "../api";
import { type Catalog, type Selection, datasetLabel } from "../collection";
import { type ScheduleTask } from "../types";
import {
  Estimate,
  poolDraft,
  poolOptions,
  type Pool,
  type Rule,
} from "./PlanRules";
import { useSources } from "./SourceManager";
const defaultStockRule: Rule = {
  scope: "mix",
  pools: ["watch", "dragon", "picks"],
};
export type Clock = {
  code: string;
  name: string;
  owners: Record<string, string[]>;
  managed: boolean;
  enabled: boolean;
  revision: number;
  revisions?: Record<string, number>;
  refresh_minutes?: Record<string, number>;
  schedule_type: string;
  config: {
    time?: string;
    weekdays_only?: boolean;
    expression?: string;
    every?: number;
    unit?: string;
  };
  summary: string;
  next_run_at?: string;
  active: { datasets?: string[]; id: number; state: string; progress: number; plan_code: string }[];
  last?: { state: string; created: string };
};
export type Item = {
  name: string;
  code: string;
  clock: Clock;
  tasks: ScheduleTask[];
  selected: string[];
};
type Draft = Rule & {
  owner: string;
  ds: string;
  enabled: boolean;
  wide: boolean;
  legacy: boolean;
};
const indices: Record<string, string> = {
  "000300": "沪深300",
  "000905": "中证500",
  "000016": "上证50",
  "000852": "中证1000",
  "000903": "中证100",
  "000906": "中证800",
};
const time = (value?: string) =>
  value
    ? new Date(value).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
      })
    : "";
/** 将目录按数据集显示，旧计划只取属于本时钟的选择，跨组授权由服务端合并。 */
export function Configure({
  row,
  catalog,
  save,
  pending,
  enable,
}: {
  row: Item;
  catalog: Catalog;
  save: (data: unknown) => void;
  pending: boolean;
  enable: boolean;
}) {
  const plan = row.clock;
  const [kind, setKind] = useState(plan.schedule_type);
  const [intervals, setIntervals] = useState(plan.refresh_minutes ?? {});
  const [revisions, setRevisions] = useState(plan.revisions ?? {});
  const [config, setConfig] = useState(plan.config);
  const [enabled, setEnabled] = useState(
    enable ||
      plan.enabled ||
      (!plan.managed &&
        row.tasks
          .filter((t) =>
            t.collection?.datasets.some((ds) =>
              plan.owners[t.code].includes(ds),
            ),
          )
          .every((t) => t.enabled) &&
        row.selected.length > 0),
  );
  const [rate, setRate] = useState<number | null>(null);
  const { data: sources } = useSources();
  const [retries, setRetries] = useState<number | null>(null);
  const [delay, setDelay] = useState<number | null>(null);
  const [preview, setPreview] = useState(false);
  const [search, setSearch] = useState("");
  const [targets, setTargets] = useState<Record<string, string[]>>(() =>
    Object.assign({}, ...row.tasks.map((t) => t.collection?.targets ?? {})),
  );
  const [full, setFull] = useState<string[]>(() => {
    const saved = row.tasks.find((t) => t.code === "boards")?.collection;
    return saved?.all_boards ?? [];
  });
  const [exchanges, setExchanges] = useState(
    row.tasks.find((t) => t.collection?.exchanges?.length)?.collection
      ?.exchanges ?? ["SH", "SZ", "BJ"],
  );
  // 只有空白草稿使用预设，用户明确清空后也应保留空选择。
  const marketDefault = plan.code !== "finance";
  const initial = !plan.managed && !row.selected.length;
  const selectable = (r: Pick<Draft, "legacy" | "ds">) =>
    !r.legacy && !!catalog.options[r.ds]?.auto?.length;
  const [items, setItems] = useState<Draft[]>(() => {
    // 日线附加项在其他计划已有主配置，首次全选不重复派发或扩大财务范围。
    const primary = new Set(row.tasks
      .filter(t => !["quotes", "universe"].includes(t.code))
      .flatMap(t => plan.owners[t.code]));
    const drafts: Draft[] = row.tasks.flatMap((t) => {
      const old = t.collection,
        wide = ["quotes", "universe"].includes(t.code);
      return plan.owners[t.code]
        .filter(
          (ds) =>
            !(
              ds === "分钟" &&
              t.code === "prices" &&
              !old?.datasets.includes(ds)
            ),
        )
        .map((ds) => {
          const rule = old?.rules?.[ds];
          const legacy = !!(
            old?.markets?.length ||
            old?.symbols?.length ||
            old?.source === "csv"
          );
          return {
            owner: t.code,
            ds,
            wide,
            legacy,
            enabled:
              !!old?.datasets.includes(ds) ||
              (initial &&
                selectable({ legacy, ds }) &&
                (!wide || (marketDefault && primary.has(ds)))),
            ...rule,
            source:
              rule?.source ||
              (wide || legacy || old?.datasets.includes(ds)
                ? old?.source
                : undefined) ||
              "auto",
            years: rule?.years || old?.years || (wide ? 5 : 3),
            ...poolDraft(
              !legacy &&
                !wide &&
                !catalog.public.includes(ds) &&
                !old?.datasets.includes(ds)
                ? (marketDefault ? { scope: "market" } : defaultStockRule)
                : rule,
            ),
          };
        });
    });
    // 历史双范围只形成一行。已有全市场优先，同范围分钟线优先实时执行器。
    const chosen = new Map<string, Draft>();
    for (const d of drafts.filter((i) => i.enabled)) {
      const prior = chosen.get(d.ds);
      if (!prior || d.wide || d.owner === "realtime") chosen.set(d.ds, d);
    }
    return drafts.map((d) => ({ ...d, enabled: chosen.get(d.ds) === d }));
  });
  // 目录保留执行器边界。界面按数据集归并，避免全选时同时启动全市场和逐股任务。
  const variants = new Map<string, Draft[]>();
  for (const item of items) {
    const group = variants.get(item.ds) ?? [];
    group.push(item);
    variants.set(item.ds, group);
  }
  const groups = Array.from(variants.values());
  const extras = groups
    .filter((g) => g.length === 1 && g[0].owner === "universe")
    .flat();
  const rows = groups
    .filter((g) => !extras.includes(g[0]))
    .map((g) => g.find((i) => i.enabled) ?? g.find((i) => !i.wide) ?? g[0]);
  // 两个方向共享成员名称，独立保留板块范围与股票池授权。
  const memberName = (r: Draft) => datasetLabel(r.ds).replace("（个股反查）", "");
  const paired = new Map<string, Draft[]>();
  for (const r of rows) {
    const key = memberName(r);
    paired.set(key, [...(paired.get(key) ?? []), r]);
  }
  const visible = [...paired.values()].filter(group =>
    group.some(r => datasetLabel(r.ds).includes(search))
  ).flat();
  function scopePicker(r: Draft) {
    const group = variants.get(r.ds)!;
    const wide = group.find((i) => i.wide);
    const stock = !r.wide ? r : group.find((i) => !i.wide);
    if (!stock || (r.legacy && !wide))
      return r.wide ? "全市场" : "保留原指定范围";
    const custom = ["stocks", "board"].includes(r.scope ?? "");
    const reversible = ["同花顺个股行业", "同花顺个股概念"].includes(r.ds);
    const options = stock.legacy
      ? []
      : reversible
        ? [
            ...poolOptions,
            { value: "rotation", label: "名录轮换（每次另取最多 50 股）" },
          ]
        : poolOptions;
    const value = r.wide || r.scope === "market"
      ? ["wide"]
      : r.legacy || custom
        ? ["original"]
        : (r.pools ?? []);
    return (
      <>
        {" "}
        <Select<string[]>
          mode="multiple"
          aria-label={datasetLabel(r.ds) + "范围"}
          placeholder="选择股票池"
          style={{ width: "100%" }}
          disabled={!r.enabled && !wide}
          value={value}
          showSearch={false}
          labelRender={({ value, label }) =>
            value === "original" ? "原有范围" : label
          }
          options={[...options, { value: "wide", label: "全市场" }]}
          onChange={(values) => {
            // 全市场与个股共用一个指标，最后选择的模式生效，避免同批重复派发。
            const all = values.at(-1) === "wide";
            const pools = values.filter((v): v is Pool =>
              options.some((o) => o.value === v),
            );
            if (!all && stock.legacy) return;
            const target = all && wide ? wide : stock;
            setItems(
              items.map((i) => {
                if (i.ds !== r.ds) return i;
                if (i !== target) return { ...i, enabled: false };
                return all
                  ? { ...i, enabled: true, scope: i.wide ? "inherit" : "market", pools: [] }
                  : {
                      ...i,
                      enabled: true,
                      pools,
                      scope:
                        pools.length === 1 && pools[0] === "watch"
                          ? "inherit"
                          : "mix",
                    };
              }),
            );
          }}
        />
        {r.enabled && value.includes("dragon") && (
          <InputNumber
            aria-label={datasetLabel(r.ds) + "龙虎榜交易日数"}
            prefix="龙虎榜近"
            suffix="个交易日"
            min={1}
            max={2147483647}
            precision={0}
            disabled={!r.enabled}
            value={r.dragon_days ?? 5}
            onChange={(v) => change(r, { dragon_days: v ?? 5 })}
            style={{ width: "100%" }}
          />
        )}
      </>
    );
  }
  function change(r: Draft, patch: Partial<Draft>) {
    setItems(
      items.map((x) =>
        x === r
          ? { ...x, ...patch }
          : r.wide && x.owner === r.owner && (patch.source || patch.years)
            ? { ...x, ...patch }
            : x,
      ),
    );
  }
  const base = plan.code === "base";
  const canExpand = (r: Draft) =>
    r.ds.startsWith("同花顺") && ["auto", "ths"].includes(r.source ?? "auto");
  const expanded = (r: Draft) => full.includes(r.ds) && canExpand(r);
  const needsDirectory = (i: Draft) =>
    selectable(i) &&
    base &&
    i.ds === "同花顺板块目录" &&
    items.some((r) => r.enabled && expanded(r));
  const selected = items.filter((i) => i.enabled || needsDirectory(i));
  const kinds = [
    ...new Set(
      selected
        .filter((r) => !expanded(r))
        .flatMap((r) => catalog.target_kinds?.[r.ds] ?? []),
    ),
  ];
  const values = (k: string) =>
    targets[k] ?? catalog.target_defaults?.[k] ?? [];
  // 目标按执行器与类别共享。行内显示具体联动项，保存协议仍使用原来的 targets。
  function targetPicker(r: Draft, k: string) {
    const label: string =
      (
        {
          index: "指数",
          ths_industry: "行业名称",
          ths_concept: "概念名称",
          fund: "基金代码",
          bond: "转债代码",
          pb: "指数名称",
        } as Record<string, string>
      )[k] ?? k;
    const linked = Object.keys(catalog.target_kinds ?? {}).filter(
      (ds) => ds !== r.ds && catalog.target_kinds?.[ds] === k,
    );
    if (["ths_industry", "ths_concept"].includes(k))
      return (
        <BoardTargets
          dataset={datasetLabel(r.ds)}
          label={k.endsWith("industry") ? "行业" : "概念板块"}
          disabled={!r.enabled}
          all={expanded(r)}
          canUseDirectory={canExpand(r)}
          directory={catalog.target_choices?.[k]}
          examples={catalog.target_defaults?.[k]}
          selected={values(k)}
          onAll={(value) =>
            setFull((prev) =>
              value ? [...prev, r.ds] : prev.filter((d) => d !== r.ds),
            )
          }
          onChange={(names) => setTargets({ ...targets, [k]: names })}
        />
      );
    const directory = catalog.target_choices?.[k];
    const choices = directory?.length
      ? directory
      : catalog.target_defaults?.[k];
    return (
      <div style={{ display: "grid", gap: 4, minWidth: 0 }}>
        <Typography.Text type="secondary">
          {label} ·{" "}
          {choices
            ? (directory?.length ? "本地目录" : "参考名称") +
              choices.length +
              " 项，最多选 20 项"
            : "可多选"}
        </Typography.Text>
        <Select
          mode={k === "index" ? "multiple" : "tags"}
          aria-label={k === "index" ? "指数选择" : k + "对象"}
          style={{ width: "100%" }}
          maxCount={20}
          disabled={!r.enabled}
          placeholder={
            k === "index"
              ? "选择指数"
              : choices
                ? "搜索或输入名称后按回车"
                : "输入" + label + "后按回车"
          }
          status={r.enabled && !values(k).length ? "error" : undefined}
          showSearch
          optionFilterProp={k === "index" ? "label" : "value"}
          options={
            k === "index"
              ? [
                  ...new Set([
                    ...Object.keys(indices),
                    ...(catalog.target_defaults?.index ?? []),
                    ...row.tasks.flatMap(
                      (t) => t.collection?.targets?.index ?? [],
                    ),
                  ]),
                ].map((value) => ({
                  value,
                  label: indices[value]
                    ? indices[value] + " · " + value
                    : value,
                }))
              : choices?.map((value) => ({ value, label: value }))
          }
          value={values(k)}
          onChange={(v) => setTargets({ ...targets, [k]: v })}
        />
        {linked.length > 0 && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            与{linked.map(datasetLabel).join("、")}共用名单
          </Typography.Text>
        )}
      </div>
    );
  }
  const available = rows.filter(selectable);
  const checked = available.filter((item) => selected.includes(item)).length;
  const parts: Record<string, Selection> = {};
  for (const task of row.tasks) {
    const rows = selected.filter((i) => i.owner === task.code);
    if (!rows.length) continue;
    const old = task.collection;
    const first = rows[0];
    const datasets = rows.map((r) => r.ds);
    const targetKinds = [
      ...new Set(datasets.flatMap((ds) => catalog.target_kinds?.[ds] ?? [])),
    ];
    const part: Selection = {
      source: first.wide || first.legacy ? first.source! : "auto",
      years: first.years!,
      datasets,
      retries: retries ?? old?.retries ?? 1,
      retry_delay: delay ?? old?.retry_delay ?? 2,
      targets: Object.fromEntries(
        targetKinds
          .filter((k) => targets[k]?.length)
          .map((k) => [k, targets[k]]),
      ),
    };
    if (first.wide) part.exchanges = exchanges;
    else if (first.legacy) {
      part.symbols = old?.symbols;
      part.markets = old?.markets;
    } else
      part.rules = Object.fromEntries(
        rows.map((r) => [
          r.ds,
          {
            scope: r.scope,
            ...(r.scope === "mix"
              ? {
                  pools: r.pools,
                  dragon_days: r.pools?.includes("dragon")
                    ? (r.dragon_days ?? 5)
                    : undefined,
                }
              : {}),
            years: r.years,
            source: r.source,
            stocks: r.scope === "stocks" ? r.stocks : [],
            kind: r.kind,
            board: r.scope === "board" ? r.board : "",
          },
        ]),
      );
    if (task.code === "boards") {
      const chosen = rows.filter(expanded).map((r) => r.ds);
      part.all_boards = chosen;
    }
    parts[task.code] = part;
  }
  const timing = useQuery({
    queryKey: ["collection", "schedule-preview", kind, config],
    retry: false,
    queryFn: () =>
      request<{ next_runs: string[] }>("schedules/preview", "POST", {
        schedule_type: kind,
        schedule_config: config,
      }),
  });
  function updateRule({ ds }: Draft) {
    const strategy = catalog.strategies?.[ds];
    if (strategy === "whole") return "interval";
    if (["range", "period", "cycle", "intraday"].includes(strategy ?? "")) return "revision";
  }
  const showRules = rows.some(updateRule);
  const extraRules = extras.filter(r => r.enabled && updateRule(r));
  function ruleInput(r: Draft) {
    const rule = updateRule(r);
    if (!rule) return "—";
    const { ds } = r;
    const revision = rule === "revision";
    const update = revision ? setRevisions : setIntervals;
    return (
      <Flex align="center" gap={6}>
        {revision ? "回看" : "间隔"}
        <InputNumber
          style={{ width: 104 }}
          aria-label={datasetLabel(ds) + (revision ? "修订回看天数" : "刷新间隔分钟")}
          disabled={!selected.includes(r) || r.legacy}
          min={revision ? 0 : 1}
          max={revision ? 366 : 1439}
          precision={0}
          suffix={revision ? "天" : "分钟"}
          placeholder={revision ? undefined : "每日"}
          value={revision ? revisions[ds] ?? 0 : intervals[ds] || null}
          onChange={value => update(prev => ({ ...prev, [ds]: value ?? 0 }))}
        />
      </Flex>
    );
  }
  const wide = selected.some((r) => r.wide);
  const invalidMix = (r: Draft) => r.scope === "mix" && !r.pools?.length;
  const invalid = selected.some(invalidMix)
    ? "请至少勾选一个股票池"
    : kinds.some((k) => !values(k).length)
      ? "请填写对应行的采集对象，或取消勾选该数据集"
      : enabled && !selected.length
        ? "启用前请勾选数据集"
        : wide && !exchanges.length
          ? "请指定交易所"
          : parts.universe && !parts.universe.datasets.includes("日线")
            ? "全市场行情需同时选择日线"
            : selected.some(
                  (r) =>
                    !r.legacy && !catalog.options[r.ds]?.[r.source!]?.length,
                )
              ? "所选来源不支持当前数据集"
              : "";
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Flex gap={12} align="center" wrap>
        <Switch
          checked={enabled}
          onChange={setEnabled}
          aria-label="自动定时调度"
        />{" "}
        自动调度
      </Flex>
      <PlanTiming
        plan={plan}
        onChange={(k, c) => {
          setKind(k);
          setConfig(c);
        }}
      />
      {timing.data && (
        <Typography.Text type="secondary">
          预计触发（北京时间） · {timing.data.next_runs.map(time).join(" / ")}
        </Typography.Text>
      )}
      {timing.isError && (
        <Alert type="warning" message="请核对调度时间或表达式" />
      )}
      <Flex gap={8} wrap align="center">
        请求限速
        <InputNumber
          min={6}
          max={200}
          style={{ width: 142 }}
          placeholder="沿用原限速"
          value={rate}
          onChange={setRate}
        />{" "}
        次/分钟
      </Flex>
      <Flex gap={8} wrap align="center">
        网络异常重试
        <InputNumber
          aria-label="网络异常重试"
          min={0}
          max={3}
          precision={0}
          placeholder="沿用"
          value={retries}
          onChange={setRetries}
        />
        次 重试前等待
        <InputNumber
          aria-label="重试前等待"
          min={1}
          max={30}
          precision={0}
          placeholder="沿用"
          value={delay}
          onChange={setDelay}
        />
        秒
      </Flex>

      {!plan.managed && row.tasks.some((t) => t.enabled) && (
        <Alert
          type="warning"
          message="保存后，这些数据集统一使用上方频率。请核对原计划中已开启和已关闭的项目。"
          description={row.tasks
            .filter((t) => t.enabled)
            .map((t) => t.name + " · " + t.schedule_summary)
            .join("，")}
        />
      )}
      {plan.code === "live" && (
        <Alert
          type="info"
          message="盘中仅在交易时段调度。集合竞价单独于 09:25 触发。"
        />
      )}
      {plan.code === "capital" && (
        <Alert
          type="info"
          message="17:30、17:50 检查当日龙虎榜、席位、六类池，仅补采已选的缺失项目。"
        />
      )}
      {selected.some(r => r.scope === "market") && (
        <Alert type="warning" message="全市场个股项按各自来源支持的市场读取本地证券名录，可能产生大量请求。名录为空的市场会跳过。"/>
      )}
      {wide && (
        <Alert
          type="warning"
          message={
            <>
              以下项目采集所选交易所的全部股票，可能产生大量请求
              <br />
              {selected
                .filter((i) => i.wide)
                .map((i) => datasetLabel(i.ds))
                .join("、")}
              。修改其中一项的数据源或年限会同步到其他全市场项，个股项不受影响。
            </>
          }
          description={
            <Select
              aria-label="全市场范围"
              mode="multiple"
              style={{ width: "100%" }}
              options={["上海（SH）", "深圳（SZ）", "北京（BJ）"].map(
                (label, i) => ({ label, value: ["SH", "SZ", "BJ"][i] }),
              )}
              value={exchanges}
              onChange={setExchanges}
            />
          }
        />
      )}
      {extras.length > 0 &&
        (parts.universe?.datasets.includes("日线") ||
          extras.some((i) => i.enabled)) && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Typography.Text>全市场日线附加项（可选）</Typography.Text>
            <Select
              mode="multiple"
              aria-label="全市场日线附加项"
              style={{ width: "100%" }}
              placeholder="留空则不额外采集股本、财务指标或资金分档"
              value={extras.filter((i) => i.enabled).map((i) => i.ds)}
              options={extras.map((i) => ({
                value: i.ds,
                label: datasetLabel(i.ds),
              }))}
              onChange={(ds: string[]) =>
                setItems(
                  items.map((i) =>
                    extras.includes(i)
                      ? { ...i, enabled: ds.includes(i.ds) }
                      : i,
                  ),
                )
              }
            />
            {extraRules.length > 0 && (
              <Flex gap={16} wrap>
                {extraRules.map(r => (
                  <Flex key={r.ds} gap={8} align="center">
                    {datasetLabel(r.ds)}
                    {ruleInput(r)}
                  </Flex>
                ))}
              </Flex>
            )}
            <Typography.Text type="secondary">
              股本、财务指标、资金分档的个股范围分别在基础数据、财务与公司事件、资金流向与市场情绪中配置。选择附加项会额外采集全市场。
            </Typography.Text>
          </Space>
        )}
      <Flex justify="space-between" align="center">
        <Checkbox
          checked={checked > 0 && checked === available.length}
          indeterminate={checked > 0 && checked < available.length}
          disabled={!available.length}
          onChange={(event) => {
            const enabled = event.target.checked;
            setItems(
              items.map((item) =>
                selectable(item) && (!enabled || available.includes(item))
                  ? { ...item, enabled }
                  : item,
              ),
            );
          }}
        >
          全选可用项
        </Checkbox>
        <strong>已选 {new Set(selected.map((i) => i.ds)).size} 项</strong>
        {selected.some(
          (i) =>
            !i.wide &&
            !i.legacy &&
            !catalog.public.includes(i.ds) &&
            ["watch", "inherit"].includes(i.scope ?? "inherit"),
        ) && (
          <Button
            size="small"
            onClick={() =>
              setItems(
                items.map((i) =>
                  i.enabled &&
                  !i.wide &&
                  !i.legacy &&
                  !catalog.public.includes(i.ds) &&
                  ["watch", "inherit"].includes(i.scope ?? "inherit")
                    ? { ...i, ...defaultStockRule }
                    : i,
                ),
              )
            }
          >
            仅自选项加入龙虎榜和每日精选
          </Button>
        )}
        <Input.Search
          placeholder="查找数据集"
          allowClear
          style={{ maxWidth: 230 }}
          onChange={(e) => setSearch(e.target.value)}
        />
      </Flex>
      <Table<Draft>
        size="small"
        pagination={false}
        scroll={{ x: showRules ? 890 : 730, y: 410 }}
        rowKey={(r) => r.owner + r.ds}
        dataSource={visible}
        columns={[
          {
            title: "启用",
            width: 60,
            render: (_, r) => (
              <Checkbox
                aria-label={datasetLabel(r.ds)}
                checked={selected.includes(r)}
                disabled={needsDirectory(r) || (!r.enabled && !selectable(r))}
                onChange={(e) => change(r, { enabled: e.target.checked })}
              />
            ),
          },
          {
            title: "数据集",
            width: 150,
            onCell: r => {
              const group = paired.get(memberName(r))!;
              return { rowSpan: group[0] === r ? group.length : 0 };
            },
            render: (_, r) => (
              <>
                {memberName(r)}{" "}
                {!r.legacy && !catalog.options[r.ds]?.auto?.length && (
                  <Tag>暂不支持联网</Tag>
                )}
                {r.wide && <Tag color="orange">全市场</Tag>}
              </>
            ),
          },
          {
            title: "采集范围",
            width: 250,
            render: (_, r) =>
              r.wide || r.legacy ? (
                scopePicker(r)
              ) : catalog.target_kinds?.[r.ds] ? (
                <>{paired.get(memberName(r))!.length > 1 && <div>按板块采集</div>}
                {targetPicker(r, catalog.target_kinds[r.ds])}</>
              ) : catalog.public.includes(r.ds) ? (
                base ? (
                  "公共数据 · 全量"
                ) : (
                  "公共数据"
                )
              ) : (
                <Space direction="vertical" style={{ width: "100%" }}>
                  {paired.get(memberName(r))!.length > 1 && <span>按个股反查</span>}
                  {scopePicker(r)}
                  {r.enabled && r.pools?.includes("rotation") && (
                    <Typography.Text type="secondary">
                      仅在本项轮换，优先补未采集股票。个股反查仅覆盖已观测范围。
                    </Typography.Text>
                  )}
                  {(r.scope === "mix" || r.scope === "market") &&
                    r.enabled &&
                    !r.pools?.includes("rotation") && (
                      <>
                        <Button
                          type="link"
                          size="small"
                          disabled={!!invalidMix(r)}
                          onClick={() =>
                            setItems(
                              items.map((item) =>
                                item.enabled &&
                                !item.wide &&
                                !(r.scope === "market" && variants.get(item.ds)?.some(i => i.wide)) &&
                                !item.pools?.includes("rotation") &&
                                !item.legacy &&
                                !catalog.public.includes(item.ds) &&
                                !["board", "stocks"].includes(item.scope ?? "")
                                  ? { ...item, ...poolDraft(r) }
                                  : item,
                              ),
                            )
                          }
                        >
                          应用到本计划其他个股项
                        </Button>
                      </>
                    )}
                </Space>
              ),
          },
          {
            title: "数据来源",
            width: 180,
            render: (_, r) =>
              r.ds.startsWith("同花顺") ? (
                <span>同花顺（固定）</span>
              ) : catalog.eastmoney_routes?.[r.ds] && !r.legacy ? (
                <Select
                  aria-label={datasetLabel(r.ds) + "来源"}
                  style={{ width: "100%" }}
                  disabled={
                    !selected.includes(r) ||
                    !!catalog.options[r.ds]?.[r.source!]?.length
                  }
                  value={
                    catalog.options[r.ds]?.[r.source!]?.length
                      ? "auto"
                      : undefined
                  }
                  placeholder="旧来源已停用，请重选"
                  options={[{ value: "auto", label: "东方财富（固定）" }]}
                  onChange={(source) => change(r, { source })}
                />
              ) : (
                <Select
                  style={{ width: "100%" }}
                  disabled={!selected.includes(r) || r.legacy}
                  aria-label={datasetLabel(r.ds) + "来源"}
                  value={r.source}
                  options={Object.keys(catalog.options[r.ds] ?? {})
                    .filter(
                      (v) =>
                        v !== "csv" &&
                        (r.owner !== "quotes" ||
                          ["auto", "tencent"].includes(v)),
                    )
                    .map((value) => ({
                      value,
                      label: catalog.names[value],
                      disabled:
                        sources?.options.disabled.includes(value) ||
                        !!(
                          sources?.licensed?.[value] &&
                          !sources.licensed[value].configured
                        ),
                    }))}
                  onChange={(source) => change(r, { source })}
                />
              ),
          },
          {
            title: "年限",
            width: 90,
            render: (_, r) =>
              r.ds === "行情快照" ? (
                "仅最新"
              ) : (
                <InputNumber
                  style={{ width: 74 }}
                  value={r.years}
                  disabled={!selected.includes(r) || r.legacy}
                  min={1}
                  max={10}
                  precision={0}
                  onChange={(v) => change(r, { years: v ?? 1 })}
                />
              ),
          },
          {
            title: "更新规则",
            width: 160,
            hidden: !showRules,
            render: (_, r) => ruleInput(r),
          },
        ]}
      />
      {(showRules || extraRules.length > 0) && (
        <Typography.Text type="secondary">
          回看 0 天只补首尾，盘中数据始终刷新当日。刷新间隔留空为每日一次，跨日重新获取，仅在计划触发时判断是否到期。
        </Typography.Text>
      )}
      {selected.some((r) =>
        r.source === "auto"
          ? Object.values(catalog.auto_routes?.[r.ds] ?? {}).some((route) =>
              route.includes("tushare_pro"),
            )
          : r.source && sources?.licensed?.[r.source],
      ) && (
        <Alert
          type="warning"
          message="授权平台按接口检查权限和额度"
          description="自动择源优先使用已配置并启用的 Tushare，缺数时尝试备用来源。手工指定平台仅使用该平台。部分接口每小时仅能请求一次。"
        />
      )}
      <Typography.Text type="secondary">
        龙虎榜天数按项目设置，每日精选天数在「采集管理 →
        全局配置」统一设置。采集范围可多选，合并去重。全市场与个股范围互斥。待结算不受精选天数限制，按需勾选。年限单独控制历史数据回溯。时间均为北京时间。
      </Typography.Text>
      {invalid && <Alert type="warning" message={invalid} />}
      <Space>
        <Button
          disabled={!!invalid || !selected.length}
          onClick={() => setPreview(!preview)}
        >
          预览采集范围
        </Button>
        <Button
          loading={pending}
          type="primary"
          disabled={
            !!invalid ||
            timing.isError ||
            (kind === "cron" && !config.expression?.trim()) ||
            (kind === "daily" && !config.time)
          }
          onClick={() =>
            save({
              enabled,
              schedule_type: kind,
              config,
              parts,
              revision: plan.revision,
              refresh_minutes: Object.fromEntries(Object.entries(intervals).filter(
                ([ds, minutes]) => minutes > 0 && selected.some(r => r.ds === ds)
              )),
              revisions: Object.fromEntries(Object.entries(revisions).filter(
                ([ds, days]) => days > 0 && selected.some(r => r.ds === ds)
              )),
              rate,
            })
          }
        >
          保存配置
        </Button>
      </Space>
      {preview &&
        selected
          .filter((r) => r.source === "auto")
          .map((r) => (
            <div key={r.owner + r.ds}>
              {datasetLabel(r.ds)} ·{" "}
              {Object.entries(catalog.auto_routes?.[r.ds] ?? {})
                .map(
                  ([market, providers]) =>
                    market +
                    " " +
                    (catalog.eastmoney_routes?.[r.ds]
                      ? "东方财富"
                      : providers
                          .map((k) => catalog.names[k] ?? k)
                          .join(" → ")),
                )
                .join(" / ")}
            </div>
          ))}
      {preview &&
        Object.entries(parts).map(([o, part]) => (
          <Estimate
            key={o}
            plan={part}
            rate={
              rate ??
              row.tasks.find((t) => t.code === o)?.requests_per_minute ??
              60
            }
          />
        ))}
    </Space>
  );
}
