import {
  Alert,
  Button,
  Collapse,
  Input,
  InputNumber,
  Select,
  Space,
  Switch,
  Tag,
  Typography,
  message,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import { request } from "../api";
import { datasetLabel, type Catalog, type Selection } from "../collection";

export type Rule = {
  scope?: string;
  years?: number;
  source?: string;
  stocks?: string[];
  kind?: string;
  board?: string;
};
export type Rules = Record<string, Rule>;
export const scopes: Record<string, string> = {
  inherit: "我的自选",
  watch: "我的自选",
  dragon: "龙虎榜",
  union: "自选＋龙虎榜",
  picks: "每日精选",
  stocks: "指定股票",
  board: "指定板块",
};
const layers = ["", "公共数据", "基础行情", "重点研究", "深度研究"];

/** 行内覆盖只影响已勾选的数据集。 */
export function PlanRules({
  catalog,
  plan,
  change,
}: {
  catalog: Catalog;
  plan: Selection;
  change: (r: Rules) => void;
}) {
  const rules = plan.rules ?? {};
  return (
    <Space direction="vertical" style={{ width: "100%", marginBottom: 16 }}>
      <Typography.Text type="secondary">
        个股默认使用我的自选。龙虎榜包含近 20 个交易日上榜、近 10
        个交易日精选及待结算股票。全市场逐股采集需单独配置全市场计划。
      </Typography.Text>
      {plan.datasets.map((ds) => {
        const rule = rules[ds] ?? {};
        const patch = (p: Rule) =>
          change({ ...rules, [ds]: { ...rule, ...p } });
        const layer = catalog.layers?.[ds];
        return (
          <div key={ds}>
            <Space wrap>
              <Typography.Text strong>{datasetLabel(ds)}</Typography.Text>
              {layer && (
                <Tag>
                  L{layer} {layers[layer]}
                </Tag>
              )}
              {!catalog.public.includes(ds) && (
                <Select
                  aria-label={ds + "范围"}
                  style={{ width: 150 }}
                  value={
                    rule.scope === "watch"
                      ? "inherit"
                      : (rule.scope ?? "inherit")
                  }
                  options={Object.entries(scopes)
                    .filter(([key]) => key !== "watch")
                    .map(([value, label]) => ({
                      value,
                      label,
                    }))}
                  onChange={(scope) => patch({ scope })}
                />
              )}
              <Select
                aria-label={ds + "来源"}
                style={{ width: 145 }}
                allowClear
                placeholder="继承来源"
                value={rule.source ?? undefined}
                onChange={(source) => patch({ source })}
                options={Object.keys(catalog.options[ds] ?? {})
                  .filter((v) => v !== "csv")
                  .map((value) => ({ value, label: catalog.names[value] }))}
              />
              <InputNumber
                aria-label={ds + "年限"}
                min={1}
                max={10}
                precision={0}
                placeholder={String(plan.years)}
                value={rule.years}
                onChange={(v) => patch({ years: v ?? undefined })}
              />
              年
              {rules[ds] && (
                <Button
                  type="link"
                  onClick={() => {
                    const next = { ...rules };
                    delete next[ds];
                    change(next);
                  }}
                >
                  重置
                </Button>
              )}
            </Space>
            {rule.scope === "stocks" && (
              <Select
                mode="tags"
                aria-label="指定股票"
                style={{ width: "100%" }}
                tokenSeparators={[" ", ",", "，"]}
                placeholder="例如 SH.600000"
                value={rule.stocks}
                onChange={(stocks) => patch({ stocks })}
              />
            )}
            {rule.scope === "board" && (
              <Space>
                <Select
                  value={rule.kind ?? "行业成员"}
                  options={["行业成员", "概念成员"].map((value) => ({ value }))}
                  onChange={(kind) => patch({ kind })}
                />
                <Input
                  placeholder="本地板块名称"
                  value={rule.board}
                  onChange={(e) => patch({ board: e.target.value })}
                />
              </Space>
            )}
          </div>
        );
      })}
    </Space>
  );
}

/** 单次预览只查询本地水位。 */
export function Estimate({ plan, rate }: { plan: Selection; rate: number }) {
  const q = useQuery({
    queryKey: ["estimate", plan],
    queryFn: () =>
      request<
        Record<
          string,
          { stocks: number; requests: number; covered: number; added: number }
        >
      >("schedules/estimate", "POST", plan),
    retry: false,
  });
  if (!q.data)
    return (
      <div>{q.isError ? "无法估算，请核对范围" : "正在读取本地水位…"}</div>
    );
  return (
    <Alert
      type="info"
      message="按水位首尾和每日一条粗估，分页、稀疏事件及分钟数据偏差较大"
      description={Object.entries(q.data).map(([ds, r]) => (
        <div key={ds}>
          {datasetLabel(ds)} · {r.stocks} 股 · 水位覆盖 {r.covered} 项 · 约{" "}
          {r.requests} 次 · 新增约 {r.added} 条 · 按限速约{" "}
          {Math.ceil((60 * r.requests) / rate)} 秒
        </div>
      ))}
    />
  );
}

type Plan = {
  code: string;
  enabled: boolean;
  options: {
    at?: string;
    weekday?: number;
    omit?: string;
    auction?: boolean;
    supplement?: boolean;
  };
};
/** 每日版次保持固定截止点，周评估与手动实验共用结果。 */
export function ResearchPlans() {
  const q = useQuery({
    queryKey: ["dragon-plans"],
    queryFn: () =>
      request<{
        plans: Plan[];
        groups: Record<string, string>;
        logs: {
          code: string;
          market: string;
          slot: string;
          state: string;
          detail: string;
        }[];
      }>("dragon/plans"),
    refetchInterval: 60000,
  });
  if (!q.data)
    return <div>{q.isError ? "研究计划读取失败" : "读取研究计划…"}</div>;
  return (
    <Collapse
      items={q.data.plans.map((p) => {
        const daily = p.code === "daily",
          o = p.options,
          logs = q.data!.logs.filter((l) => l.code === p.code);
        async function save(
          change: Partial<Plan["options"]> & { enabled?: boolean },
        ) {
          try {
            await request("dragon/plans/" + p.code, "PUT", {
              enabled: p.enabled,
              ...o,
              ...change,
            });
            await q.refetch();
          } catch {
            message.error("研究计划保存失败");
          }
        }
        return {
          key: p.code,
          label: (
            <Space wrap>
              {daily ? "龙虎榜每日研究" : "龙虎榜模型评估"}
              <Tag color={p.enabled ? "green" : "default"}>
                {p.enabled ? "已启用" : "已关闭"}
              </Tag>
              {daily
                ? "18:00"
                : "周" + "一二三四五六日"[o.weekday ?? 5] + " " + o.at}
              {logs[0]?.state}
            </Space>
          ),
          children: (
            <Space direction="vertical">
              <Space wrap>
                自动运行
                <Switch
                  checked={p.enabled}
                  onChange={(enabled) => save({ enabled })}
                />
                {daily ? (
                  <>
                    09:25 竞价
                    <Switch
                      checked={o.auction}
                      onChange={(auction) => save({ auction })}
                    />
                    18:15 补充版
                    <Switch
                      checked={o.supplement}
                      onChange={(supplement) => save({ supplement })}
                    />
                  </>
                ) : (
                  <>
                    <Select
                      aria-label="评估日"
                      value={o.weekday}
                      options={Array.from("一二三四五六日", (d, value) => ({
                        label: "周" + d,
                        value,
                      }))}
                      onChange={(weekday) => save({ weekday })}
                    />
                    <Input
                      type="time"
                      aria-label="评估时间"
                      defaultValue={o.at}
                      onBlur={(e) =>
                        e.target.value && save({ at: e.target.value })
                      }
                    />
                    <Select
                      style={{ minWidth: 160 }}
                      aria-label="消融组"
                      value={o.omit}
                      options={Object.entries(q.data!.groups).map(
                        ([value, label]) => ({ value, label }),
                      )}
                      onChange={(omit) => save({ omit })}
                    />
                  </>
                )}
              </Space>
              <Typography.Text type="secondary">
                {daily
                  ? "交易日发布预测并检查收益结算。"
                  : "使用最近收盘交易日进行滚动验证和分组消融。"}{" "}
                设置自动保存，北京时间。
              </Typography.Text>
              {logs.map((l) => (
                <div key={l.slot + l.market}>
                  {l.slot} · {l.market} · {l.state} · {l.detail}
                </div>
              ))}
            </Space>
          ),
        };
      })}
    />
  );
}
