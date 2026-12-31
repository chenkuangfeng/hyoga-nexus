import { SetFields } from "./FactorSets";
import { FeaturePicker } from "./FeaturePicker";
import { useFactorLabel } from "./FactorLabels";
import {
  App,
  Button,
  Card,
  Flex,
  Form,
  Input,
  InputNumber,
  Select,
  Space,
  Switch,
  Table,
  Tag,
} from "antd";
import { useState } from "react";
import { request } from "../../api";
import { number, required } from "./Fields";
import type { Model } from "./Signals";

type Rule = {
  field?: string;
  op?: string;
  value?: number | string;
  join?: "全部" | "任一";
  children?: Rule[];
};
type Body = {
  name: string;
  kind: string;
  scenario?: string;
  features: string[];
  weights: { field: string; weight: number }[];
  entry: Rule;
  exit: Rule;
  topk: number;
  interval: number;
  cadence: string;
};
export type Recipe = {
  id: number;
  name: string;
  kind: string;
  automatic: boolean;
  body: Body;
};
export const option = (r: Recipe) => ({
  value: r.id,
  label: r.name + " · #" + r.id + " · " + r.kind,
});
const opts = (keys: readonly string[]) => keys.map((value) => ({ value }));
const empty = (): Rule => ({ join: "全部", children: [] });
/** 受控递归条件组，不将表达式传给脚本执行器。 */
function Conditions({
  fields,
  value = empty(),
  onChange,
  depth = 0,
}: {
  fields: string[];
  value?: Rule;
  onChange?: (v: Rule) => void;
  depth?: number;
}) {
  const label = useFactorLabel();
  const change = (p: Rule) => onChange?.({ ...value, ...p });
  if (!value.children)
    return (
      <Space wrap>
        <Select
          showSearch
          style={{ width: 155 }}
          value={value.field}
          optionFilterProp="label"
          popupMatchSelectWidth={460}
          options={fields.map(label)}
          onChange={(field) => change({ field })}
        />
        <Select
          style={{ width: 88 }}
          value={value.op}
          options={opts([">", "<", ">=", "<=", "=", "上穿", "下穿"])}
          onChange={(op) => change({ op })}
        />
        <Switch
          checkedChildren="因子"
          unCheckedChildren="数值"
          checked={typeof value.value === "string"}
          onChange={(v) => change({ value: v ? "均价20" : 0 })}
        />
        {typeof value.value === "string" ? (
          <Select
            style={{ width: 155 }}
            showSearch
            value={value.value}
            optionFilterProp="label"
            popupMatchSelectWidth={460}
            options={fields.map(label)}
            onChange={(v) => change({ value: v })}
          />
        ) : (
          <InputNumber
            value={value.value}
            onChange={(v) => change({ value: v ?? 0 })}
          />
        )}
      </Space>
    );
  const children = value.children;
  return (
    <Flex
      vertical
      gap={8}
      style={{ paddingLeft: 12, borderLeft: "2px solid #91caff" }}
    >
      <Space wrap>
        <Select
          value={value.join}
          options={opts(["全部", "任一"])}
          onChange={(join) => change({ join })}
        />
        <Button
          size="small"
          onClick={() =>
            change({
              children: [
                ...children,
                { field: "close", op: ">", value: "均价20" },
              ],
            })
          }
        >
          添加条件
        </Button>
        {depth < 3 && (
          <Button
            size="small"
            onClick={() => change({ children: [...children, empty()] })}
          >
            添加条件组
          </Button>
        )}
      </Space>
      {children.map((item, i) => (
        <Flex key={i} gap={8} align="start" wrap>
          <Conditions
            fields={fields}
            depth={depth + 1}
            value={item}
            onChange={(v) =>
              change({ children: children.map((x, j) => (i === j ? v : x)) })
            }
          />
          <Button
            danger
            type="text"
            onClick={() =>
              change({ children: children.filter((_, j) => j !== i) })
            }
          >
            移除
          </Button>
        </Flex>
      ))}
    </Flex>
  );
}
export function Library({
  rows,
  refresh,
  edit,
  subscription = false,
}: {
  rows: Recipe[];
  refresh: () => void;
  edit?: (r: Recipe) => void;
  subscription?: boolean;
}) {
  const { message } = App.useApp();
  return (
    <Flex vertical gap={10}>
      <Table
        rowKey="id"
        size="small"
        dataSource={rows.filter((x) => x.kind !== "因子组合")}
        scroll={{ x: 760 }}
        columns={[
          { title: "策略版本", render: (_, r) => r.name + " #" + r.id },
          { title: "类型", render: (_, r) => <Tag>{r.kind}</Tag> },
          { title: "持仓上限", render: (_, r) => r.body.topk },
          {
            title: "调仓周期",
            render: (_, r) =>
              r.body.cadence === "按交易日"
                ? r.body.interval + " 日"
                : r.body.cadence,
          },
          ...(subscription
            ? [
                {
                  title: "盘后选股",
                  render: (_: unknown, r: Recipe) => (
                    <Switch
                      checked={r.automatic}
                      onChange={(v) =>
                        request(
                          "quant/recipes/" + r.id + "/subscribe?enabled=" + v,
                          "POST",
                        )
                          .then(refresh)
                          .catch((e) => message.error(e.message))
                      }
                    />
                  ),
                },
              ]
            : [
                {
                  title: "版本配置",
                  render: (_: unknown, r: Recipe) => (
                    <Button onClick={() => edit?.(r)}>编辑</Button>
                  ),
                },
              ]),
        ]}
      />
    </Flex>
  );
}
/** 因子集合与策略版本均只追加，载入不会改写旧任务。 */
export function Editor({
  templates = [],
  recipe,
  draft,
  keys,
  models,
  sets,
  refresh,
}: {
  recipe?: Recipe;
  draft?: Partial<Body>;
  templates?: Body[];
  keys: string[];
  models: Model[];
  sets: boolean;
  refresh: () => void;
}) {
  const [form] = Form.useForm();
  const { message } = App.useApp();
  const [busy, setBusy] = useState(false);
  const [selected, select] = useState<string>();
  const template = templates.find((t) => t.name === selected);
  const label = useFactorLabel();
  const factors = keys.filter((k) => !k.startsWith("dragon."));
  const fields = [
    "close",
    "open",
    "volume",
    "amount",
    "turnover",
    "均价5",
    "均价20",
    "均价60",
    "量比",
    "前20日最高",
    "20日涨幅",
    "波动率",
    ...factors,
  ];
  const cadence = Form.useWatch("cadence", form);
  const kind = Form.useWatch("kind", form);
  const weights: Body["weights"] = Form.useWatch("weights", form) ?? [];
  const kept = weights.filter((w) => !factors.includes(w?.field));
  const initial = {
    kind: sets ? "因子组合" : "规则",
    entry: empty(),
    exit: empty(),
    weights: [],
    include_bj: false,
    amount: 0,
    min_cap: 0,
    age: 0,
    topk: 10,
    interval: 1,
    cadence: "按交易日",
    rank_exit: 30,
    holding: 0,
    loss: 0,
    trailing: 0,
    profit: 0,
    allocation: "等权",
    fixed: 10000,
    cap: 100,
    sector_cap: 100,
    drawdown: 0,
    breadth: 0,
    trend: 0,
    volatility: 0,
    streak: 0,
  };
  return (
    <Form
      form={form}
      layout="vertical"
      initialValues={recipe?.body ?? { ...initial, ...draft }}
      onFinish={async (v) => {
        if (
          sets &&
          v.weights?.some((w: Body["weights"][number]) => !w.weight)
        ) {
          message.error("权重不能为零，请移除不使用的因子");
          return;
        }
        setBusy(true);
        try {
          const r = await request<{ id: number }>("quant/recipes", "POST", {
            ...v,
            kind: sets ? "因子组合" : v.kind,
          });
          message.success("已保存版本 #" + r!.id);
          refresh();
        } catch (e) {
          message.error((e as Error).message);
        } finally {
          setBusy(false);
        }
      }}
    >
      <Flex vertical gap={12}>
        {!sets && !recipe && templates.length > 0 && (
          <Card size="small" title="常用选股策略">
            <Flex gap={12} wrap align="center">
              <Select
                aria-label="选股模板"
                placeholder="选择策略查看说明"
                style={{ width: 205 }}
                options={opts(templates.map((t) => t.name))}
                value={selected}
                onChange={select}
              />
              <Button
                disabled={!template}
                onClick={() => {
                  if (template) {
                    form.resetFields();
                    form.setFieldsValue(structuredClone(template));
                  }
                }}
              >
                载入模板并覆盖草稿
              </Button>
            </Flex>
            {template && (
              <p>
                {template.scenario} 持仓上限 {template.topk} 只，每{" "}
                {template.interval} 个交易日调仓。
              </p>
            )}
          </Card>
        )}
        <Flex gap={14} wrap align="center">
          <Form.Item
            label={sets ? "组合名称" : "策略名称"}
            name="name"
            rules={required}
          >
            <Input maxLength={48} />
          </Form.Item>
          {!sets && (
            <Form.Item name="kind" label="策略类型">
              <Select
                style={{ width: 140 }}
                options={opts(["规则", "多因子", "模型", "混合"])}
                onChange={() => form.setFieldValue("weights", [])}
              />
            </Form.Item>
          )}
        </Flex>
        {sets ? (
          <SetFields />
        ) : (
          <>
            <Card size="small" title="股票池 · 自动排除风险标记和停牌证券">
              <Flex wrap gap={12}>
                <Form.Item
                  label="含北交所"
                  name="include_bj"
                  valuePropName="checked"
                >
                  <Switch />
                </Form.Item>
                {number("20 日均成交额下限（万元）", "amount", 0, 10000000)}
                {number("上市自然日下限", "age", 0, 10000)}
                {number("总市值下限（亿元）", "min_cap", 0, 1e9, 0.1)}
                <Form.Item name="indices" label="指数成分">
                  <Select
                    mode="multiple"
                    style={{ minWidth: 178 }}
                    placeholder="留空不限"
                    options={[
                      { value: "000300", label: "沪深300" },
                      { value: "000905", label: "中证500" },
                      { value: "000016", label: "上证50" },
                    ]}
                  />
                </Form.Item>
                {["symbols", "sectors", "concepts"].map((k, i) => (
                  <Form.Item
                    key={k}
                    name={k}
                    label={["限定证券代码", "行业名称", "概念名称"][i]}
                  >
                    <Select
                      style={{ minWidth: 200 }}
                      mode="tags"
                      tokenSeparators={[",", "，", " "]}
                      placeholder={i ? "留空不限" : "如 SH.600000"}
                    />
                  </Form.Item>
                ))}
              </Flex>
            </Card>
            <Card size="small" title="选股与买入条件">
              <Form.Item name="entry">
                <Conditions fields={fields} />
              </Form.Item>
            </Card>
            <Card
              size="small"
              title="排名打分 · 百分位加权，负权重反向，留空按成交额"
              extra={
                kind !== "模型" && (
                  <FeaturePicker
                    compact
                    limit={60 - kept.length}
                    value={weights
                      .filter((w) => factors.includes(w?.field))
                      .map((w) => w.field)}
                    onChange={(ids, suggested) =>
                      form.setFieldValue("weights", [
                        ...kept,
                        ...ids.map(
                          (field) =>
                            suggested?.find((w) => w.field === field) ??
                            weights.find((w) => w?.field === field) ?? {
                              field,
                              weight: 1,
                            },
                        ),
                      ])
                    }
                  />
                )
              }
            >
              <Form.List name="weights">
                {(items, { add, remove }) => (
                  <Flex vertical gap={6}>
                    {items.map((item) => (
                      <Space key={item.key}>
                        <Form.Item name={[item.name, "field"]} rules={required}>
                          <Select
                            style={{ width: 280 }}
                            showSearch
                            optionFilterProp="label"
                            options={[
                              ...(kind === "模型" ? [] : fields.map(label)),
                              ...(["模型", "混合"].includes(kind)
                                ? models
                                    .filter((m) => !m.parent)
                                    .map((m) => ({
                                      value: "#" + m.id,
                                      label: m.scope + " #" + m.id,
                                    }))
                                : []),
                            ]}
                          />
                        </Form.Item>
                        <Form.Item
                          name={[item.name, "weight"]}
                          rules={required}
                        >
                          <InputNumber min={-1000} max={1000} />
                        </Form.Item>
                        <Button onClick={() => remove(item.name)}>移除</Button>
                      </Space>
                    ))}
                    <Button
                      disabled={items.length >= 60}
                      onClick={() => add({ weight: 1 })}
                    >
                      添加评分项
                    </Button>
                  </Flex>
                )}
              </Form.List>
            </Card>
            <Card
              size="small"
              title="卖出规则 · 任一退出规则生效即卖出，0 表示关闭"
            >
              <Form.Item name="exit">
                <Conditions fields={fields} />
              </Form.Item>
              <Flex wrap gap={12}>
                {number("跌出排名", "rank_exit", 0, 6000)}
                {number("持有交易日", "holding", 0, 1260)}
                {number("止损 %", "loss", 0, 100, 0.1)}
                {number("移动止损 %", "trailing", 0, 100, 0.1)}
                {number("止盈 %", "profit", 0, 1000, 0.1)}
              </Flex>
            </Card>
            <Card size="small" title="仓位与风险 · 收盘决策，次日开盘执行">
              <Flex wrap gap={12}>
                {number("最多持仓", "topk", 1, 50)}
                <Form.Item label="调仓周期" name="cadence">
                  <Select
                    style={{ width: 125 }}
                    options={opts(["按交易日", "每周", "每月"])}
                  />
                </Form.Item>
                {cadence === "按交易日" &&
                  number("调仓间隔（日）", "interval", 1, 252)}
                <Form.Item name="allocation" label="分配方式">
                  <Select
                    style={{ width: 148 }}
                    options={opts(["等权", "固定金额", "按评分", "波动率倒数"])}
                  />
                </Form.Item>
                {number("固定金额", "fixed", 1, 1e12)}
                {number("单股上限 %", "cap", 0.1, 100, 0.1)}
                {number("行业上限 %", "sector_cap", 0.1, 100, 0.1)}
                {number("组合回撤 %", "drawdown", 0, 100, 0.1)}
                {number("等权市场均线过滤（日）", "trend", 0, 250)}
                {number("上涨家数占比下限 %", "breadth", 0, 100, 0.1)}
                {number("日波动率上限 %", "volatility", 0, 100, 0.1)}
                {number("连续亏损笔数", "streak", 0, 100)}
              </Flex>
            </Card>
          </>
        )}
        <Button type="primary" htmlType="submit" loading={busy}>
          保存为新版本
        </Button>
      </Flex>
    </Form>
  );
}
