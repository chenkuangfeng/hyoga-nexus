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
import { Estimate, scopes, type Rule } from "./PlanRules";
import { useSources } from "./SourceManager";
export type Clock = {
  code: string;
  name: string;
  owners: Record<string, string[]>;
  managed: boolean;
  enabled: boolean;
  revision: number;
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
  active: { id: number; state: string; progress: number; plan_code: string }[];
  last?: { state: string; created: string };
};
export type Study = {
  code: string;
  enabled: boolean;
  options: {
    auction?: boolean;
    supplement?: boolean;
    weekday?: number;
    at?: string;
    omit?: string;
  };
};
export type Research = {
  plans: Study[];
  groups: Record<string, string>;
  logs: {
    code: string;
    market: string;
    slot: string;
    updated_at: string;
    state: string;
    detail: string;
  }[];
};
export type Item = {
  name: string;
  code: string;
  clock?: Clock;
  study?: Study;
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
const members = ["行业成员", "概念成员"];
const indices: Record<string, string> = {
  "000300": "沪深300",
  "000905": "中证500",
  "000016": "上证50",
  "000852": "中证1000",
  "000903": "中证100",
  "000906": "中证800",
};
const opts = (values: string[]) =>
  values.map((value) => ({ value, label: value }));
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
  const plan = row.clock!;
  const [kind, setKind] = useState(plan.schedule_type);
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
  const [allMembers, setMembers] = useState(
    row.tasks.find(
      (t) =>
        t.code === "boards" &&
        t.collection?.datasets.some((ds) => members.includes(ds)),
    )?.collection?.all_members ??
      !row.selected.some((ds) => members.includes(ds)),
  );
  const [exchanges, setExchanges] = useState(
    row.tasks.find((t) => t.collection?.exchanges?.length)?.collection
      ?.exchanges ?? ["SH", "SZ", "BJ"],
  );
  // 只有空白草稿使用预设，用户明确清空后也应保留空选择。
  const initial = !plan.managed && !row.selected.length;
  const selectable = (r: Pick<Draft, "legacy" | "ds">) =>
    !r.legacy && !!catalog.options[r.ds]?.auto?.length;
  const [items, setItems] = useState<Draft[]>(() =>
    row.tasks.flatMap((t) => {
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
              (initial && !wide && selectable({ legacy, ds })),
            ...rule,
            source:
              rule?.source ||
              (wide || legacy || old?.datasets.includes(ds)
                ? old?.source
                : undefined) ||
              "auto",
            years: rule?.years || old?.years || (wide ? 5 : 3),
            scope: rule?.scope || "inherit",
          };
        });
    }),
  );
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
  const conflicts = groups.filter((g) => g.filter((i) => i.enabled).length > 1);
  function switchOwner(target: Draft, scope?: string) {
    setItems(
      items.map((i) =>
        i.ds !== target.ds
          ? i
          : {
              ...i,
              enabled: i === target,
              scope: i === target && scope ? scope : i.scope,
            },
      ),
    );
  }
  function scopePicker(r: Draft) {
    const group = variants.get(r.ds)!;
    const wide = group.find((i) => i.wide);
    const stock = group.find((i) => !i.wide);
    if (!stock || (r.legacy && !wide))
      return r.wide ? "全市场" : "保留原指定范围";
    const options = stock.legacy
      ? [{ label: "保留原指定范围", value: "legacy", disabled: !stock.enabled }]
      : Object.entries(scopes)
          .filter(([k]) => k !== "watch")
          .map(([value, label]) => ({ value, label }));
    return (
      <Select
        aria-label={r.ds + "范围"}
        style={{ width: "100%" }}
        disabled={!r.enabled && !wide}
        value={
          r.wide
            ? "wide"
            : r.legacy
              ? "legacy"
              : r.scope === "watch"
                ? "inherit"
                : r.scope
        }
        options={
          wide ? [...options, { label: "全市场", value: "wide" }] : options
        }
        onChange={(scope) =>
          scope === "wide" && wide
            ? switchOwner(wide)
            : switchOwner(stock, scope === "legacy" ? undefined : scope)
        }
      />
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
  const hasMembers =
    base && items.some((i) => i.enabled && members.includes(i.ds));
  const fullDirectory = hasMembers && allMembers;
  const needsDirectory = (i: Draft) =>
    fullDirectory && i.ds === "板块目录" && selectable(i);
  const selected = items.filter((i) => i.enabled || needsDirectory(i));
  const kinds = [
    ...new Set(selected.flatMap((r) => catalog.target_kinds?.[r.ds] ?? [])),
  ].filter((k) => !fullDirectory || !["industry", "concept"].includes(k));
  const values = (k: string) =>
    targets[k] ?? catalog.target_defaults?.[k] ?? [];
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
            years: r.years,
            source: r.source,
            stocks: r.scope === "stocks" ? r.stocks : [],
            kind: r.kind,
            board: r.scope === "board" ? r.board : "",
          },
        ]),
      );
    if (datasets.some((d) => ["行业成员", "概念成员"].includes(d)))
      part.all_members = allMembers;
    parts[task.code] = part;
  }
  const timing = useQuery({
    queryKey: ["collection", "schedule-preview", kind, config],
    enabled: preview,
    queryFn: () =>
      request<{ next_runs: string[] }>("schedules/preview", "POST", {
        schedule_type: kind,
        schedule_config: config,
      }),
  });
  const wide = selected.some((r) => r.wide);
  const invalid = conflicts.length
    ? "请为原先重复配置的指标选择要保留的范围"
    : base && kinds.some((k) => !values(k).length)
      ? "请选择指数或填写指定板块名称，也可以取消对应数据集"
      : enabled && !selected.length
        ? "启用前请勾选数据集"
        : wide && !exchanges.length
          ? "请指定交易所"
          : parts.universe && !parts.universe.datasets.includes("日线")
            ? "全市场行情需同时选择日线"
            : selected.some(
                  (r) =>
                    (r.scope === "stocks" && !r.stocks?.length) ||
                    (r.scope === "board" && !r.board?.trim()),
                )
              ? "请填写指定股票或板块"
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
        <Select
          aria-label="频率类型"
          value={kind}
          options={[
            { value: "daily", label: "每日" },
            { value: "interval", label: "间隔" },
            { value: "cron", label: "Cron" },
          ]}
          onChange={(v) => {
            setKind(v);
            setConfig(
              v === plan.schedule_type
                ? plan.config
                : v === "daily"
                  ? { time: "17:00", weekdays_only: true }
                  : v === "interval"
                    ? { every: 30, unit: "minutes" }
                    : { expression: "0 17 * * 1-5" },
            );
          }}
        />
        {kind === "daily" ? (
          <>
            <Input
              type="time"
              aria-label="执行时间"
              style={{ width: 140 }}
              value={config.time}
              onChange={(e) => setConfig({ ...config, time: e.target.value })}
            />
            <Checkbox
              checked={config.weekdays_only}
              onChange={(e) =>
                setConfig({ ...config, weekdays_only: e.target.checked })
              }
            >
              仅周一至周五
            </Checkbox>
          </>
        ) : kind === "cron" ? (
          <Input
            aria-label="Cron 表达式"
            value={config.expression}
            style={{ width: 220 }}
            onChange={(e) => setConfig({ expression: e.target.value })}
          />
        ) : (
          <>
            <InputNumber
              min={config.unit === "hours" ? 1 : 15}
              value={config.every}
              onChange={(v) => setConfig({ ...config, every: v ?? 30 })}
            />
            <Select
              value={config.unit}
              options={[
                { value: "minutes", label: "分钟" },
                { value: "hours", label: "小时" },
              ]}
              onChange={(unit) => setConfig({ ...config, unit })}
            />
          </>
        )}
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
      {preview && timing.data && (
        <Typography.Text type="secondary">
          接下来三次 · {timing.data.next_runs.map(time).join(" / ")}
        </Typography.Text>
      )}
      {preview && timing.isError && (
        <Alert type="warning" message="请核对调度时间或表达式" />
      )}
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
      {conflicts.map((group) => (
        <Alert
          key={group[0].ds}
          type="warning"
          message={
            datasetLabel(group[0].ds) + " 已保存多个范围，请选择要保留的一项"
          }
          description={
            <Space wrap>
              {group
                .filter((i) => i.enabled)
                .map((i) => (
                  <Button key={i.owner} onClick={() => switchOwner(i)}>
                    {i.wide
                      ? "全市场"
                      : i.legacy
                        ? "原指定范围"
                        : scopes[i.scope ?? "inherit"]}{" "}
                    · {row.tasks.find((t) => t.code === i.owner)?.name} ·{" "}
                    {catalog.names[i.source!]} · {i.years} 年
                  </Button>
                ))}
            </Space>
          }
        />
      ))}
      {wide && (
        <Alert
          type="warning"
          message="全市场项目共用来源、年限及交易所，可能产生大量请求"
          description={
            <Select
              aria-label="全市场范围"
              mode="multiple"
              style={{ width: "100%" }}
              options={opts(["SH", "SZ", "BJ"])}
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
              placeholder="仅在需要全市场覆盖时选择"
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
        scroll={{ x: 765, y: 410 }}
        rowKey={(r) => r.owner + r.ds}
        dataSource={rows.filter((r) => datasetLabel(r.ds).includes(search))}
        columns={[
          {
            title: "启用",
            width: 60,
            render: (_, r) => (
              <Checkbox
                aria-label={r.ds}
                checked={selected.includes(r)}
                disabled={needsDirectory(r) || (!r.enabled && !selectable(r))}
                onChange={(e) => change(r, { enabled: e.target.checked })}
              />
            ),
          },
          {
            title: "数据集",
            width: 158,
            render: (_, r) => (
              <>
                {datasetLabel(r.ds)}{" "}
                {!r.legacy && !catalog.options[r.ds]?.auto?.length && (
                  <Tag>暂不支持联网</Tag>
                )}
                {r.wide && <Tag color="orange">全市场</Tag>}
              </>
            ),
          },
          {
            title: "采集范围",
            width: 243,
            render: (_, r) =>
              r.wide || r.legacy ? (
                scopePicker(r)
              ) : catalog.public.includes(r.ds) ? (
                base ? (
                  members.includes(r.ds) ? (
                    allMembers ? (
                      "全部目录成员"
                    ) : (
                      "指定板块"
                    )
                  ) : r.ds === "指数成分权重" ? (
                    "指定指数"
                  ) : (
                    "公共数据 · 全量"
                  )
                ) : (
                  "公共数据"
                )
              ) : (
                <Space direction="vertical" style={{ width: "100%" }}>
                  {scopePicker(r)}
                  {r.scope === "stocks" && (
                    <Select
                      mode="tags"
                      placeholder="SH.600000"
                      style={{ width: "100%" }}
                      value={r.stocks}
                      tokenSeparators={[" ", ",", "，"]}
                      onChange={(stocks) => change(r, { stocks })}
                    />
                  )}
                  {r.scope === "board" && (
                    <Space.Compact>
                      <Select
                        value={r.kind ?? "行业成员"}
                        options={opts(["行业成员", "概念成员"])}
                        onChange={(kind) => change(r, { kind })}
                      />
                      <Input
                        value={r.board}
                        placeholder="板块名"
                        onChange={(e) => change(r, { board: e.target.value })}
                      />
                    </Space.Compact>
                  )}
                </Space>
              ),
          },
          {
            title: "数据来源",
            width: 185,
            render: (_, r) => (
              <Select
                style={{ width: "100%" }}
                disabled={!selected.includes(r) || r.legacy}
                aria-label={r.ds + "来源"}
                value={r.source}
                options={Object.keys(catalog.options[r.ds] ?? {})
                  .filter(
                    (v) =>
                      v !== "csv" &&
                      (r.owner !== "quotes" || ["auto", "tencent"].includes(v)),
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
            width: 96,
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
        ]}
      />
      {selected.some((r) => r.source && sources?.licensed?.[r.source]) && (
        <Alert
          type="warning"
          message="授权平台仅提供沪深 A 股不复权日线"
          description="采集和重试可能消耗平台额度，请在来源管理中核对凭据和限速。"
        />
      )}
      {hasMembers && (
        <Space direction="vertical" size={2}>
          <Checkbox
            checked={allMembers}
            onChange={(e) => setMembers(e.target.checked)}
          >
            全部目录成员
          </Checkbox>
          <Typography.Text type="secondary">
            {allMembers
              ? selected.some((i) => i.ds === "板块目录")
                ? "先更新板块目录，再分批采集所选类别的成员，不同步成员个股行情。"
                : "使用本地已采集的板块目录，请先确认目录可用。"
              : "仅采集指定板块，输入目录中的完整名称并按回车。"}
          </Typography.Text>
        </Space>
      )}
      {kinds.map((k) => (
        <div key={k}>
          {(
            {
              industry: "行业名称",
              concept: "概念名称",
              fund: "基金代码",
              bond: "转债代码",
              index: "指数（可多选）",
              pb: "指数名称",
            } as Record<string, string>
          )[k] ?? k}
          <Select
            mode={k === "index" ? "multiple" : "tags"}
            aria-label={k === "index" ? "指数选择" : k + "对象"}
            style={{ width: "100%" }}
            maxCount={20}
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
                : undefined
            }
            value={values(k)}
            onChange={(v) => setTargets({ ...targets, [k]: v })}
          />
        </div>
      ))}
      <Typography.Text type="secondary">
        龙虎榜含近 20 个交易日上榜股、近 10
        个交易日精选及待结算股票。时间均为北京时间。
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
          disabled={!!invalid}
          onClick={() =>
            save({
              enabled,
              schedule_type: kind,
              config,
              parts,
              revision: plan.revision,
              rate,
            })
          }
        >
          保存配置
        </Button>
      </Space>
      {preview &&
        selected
          .filter((r) => !conflicts.length && r.source === "auto")
          .map((r) => (
            <div key={r.owner + r.ds}>
              {datasetLabel(r.ds)} ·{" "}
              {Object.entries(catalog.auto_routes?.[r.ds] ?? {})
                .map(
                  ([market, providers]) =>
                    market +
                    " " +
                    providers.map((k) => catalog.names[k] ?? k).join(" → "),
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
