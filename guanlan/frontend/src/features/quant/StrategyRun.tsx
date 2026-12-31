import {
  Alert,
  Button,
  Flex,
  Form,
  Input,
  Select,
  InputNumber,
  Space,
  Switch,
} from "antd";
import { useState } from "react";
import { number, required } from "./Fields";
import { option, type Recipe } from "./Recipes";

const params = {
  topk: "持仓上限",
  interval: "调仓间隔",
  holding: "持有期",
  loss: "止损 %",
  profit: "止盈 %",
  trailing: "移动止损 %",
  rank_exit: "退出排名",
  cap: "单股上限 %",
  sector_cap: "行业上限 %",
  drawdown: "回撤 %",
  breadth: "上涨占比 %",
  volatility: "波动率 %",
};
/** 运行参数与策略编辑分离，搜索只在开发期选择一组候选。 */
export function StrategyRun({
  page,
  rows,
  submit,
  pending,
}: {
  page: string;
  rows: Recipe[];
  submit: (values: object) => void;
  pending: boolean;
}) {
  const pick = page === "pick",
    search = page === "search";
  const [initial] = useState(() => {
    const key = "quant." + page,
      id = sessionStorage.getItem(key);
    sessionStorage.removeItem(key);
    return id ? Number(id) : undefined;
  });
  const [copy] = useState(() => {
    const key = "quant.replay." + page,
      raw = sessionStorage.getItem(key);
    sessionStorage.removeItem(key);
    if (!raw) return {};
    try {
      const { recipe_id, end, days, cost, close_cost, account, execution } =
        JSON.parse(raw);
      const entries = Object.entries(
        search ? execution.search : execution.overrides,
      );
      return {
        recipe_id,
        end,
        days,
        cost,
        close_cost,
        account,
        execution,
        items: entries.map(([key, v]) =>
          search
            ? { key, values: (v as number[]).map(String) }
            : { key, value: v },
        ),
      };
    } catch {
      return {};
    }
  });
  const available = rows.filter((x) => x.kind !== "因子组合");
  const [form] = Form.useForm();
  const selected = Form.useWatch("recipe_id", form);
  const recipe = available.find((x) => x.id === selected);
  const manualTax =
    Form.useWatch(["execution", "historic_tax"], form) === false;
  const fine = Form.useWatch(["execution", "engine"], form) === "精细";
  if (!available.length)
    return <Alert message={<a href="#/quant/editor">先创建一个策略版本</a>} />;
  return (
    <Form
      form={form}
      layout="vertical"
      initialValues={{
        recipe_id: initial,
        days: 300,
        cost: 3,
        close_cost: 3,
        account: 1000000,
        execution: {
          engine: search ? "快速" : "精细",
          minimum: 5,
          slip: 0,
          tax: 5,
          historic_tax: true,
          transfer: 0.1,
          capacity: 1,
          benchmark: "同池等权",
          holdout: 30,
        },
        items: search ? [{ key: "topk", values: ["5", "10", "20"] }] : [],
        ...copy,
      }}
      onFinish={({ items, execution, ...v }) =>
        submit({
          ...v,
          end: v.end || null,
          execution: {
            ...execution,
            start: execution?.start || null,
            ...(pick
              ? {}
              : {
                  [search ? "search" : "overrides"]: Object.fromEntries(
                    items.map(
                      (p: { key: string; values: string[]; value: number }) => [
                        p.key,
                        search ? p.values.map(Number) : p.value,
                      ],
                    ),
                  ),
                }),
          },
        })
      }
    >
      <Flex gap={14} wrap>
        <Form.Item name="recipe_id" label="策略版本" rules={required}>
          <Select
            style={{ width: 270 }}
            options={available.map(option)}
            showSearch
            optionFilterProp="label"
          />
        </Form.Item>
        {number("历史交易日（含预热）", "days", 45, 1260)}
        {!pick && (
          <Form.Item label="开始日" name={["execution", "start"]}>
            <Input type="date" />
          </Form.Item>
        )}
        <Form.Item label={pick ? "信号日" : "截至日期"} name="end">
          <Input type="date" />
        </Form.Item>
      </Flex>
      {recipe && (
        <details>
          <summary>
            查看策略 · 最多 {recipe.body.topk} 只 ·{" "}
            {recipe.body.cadence === "按交易日"
              ? "每 " + recipe.body.interval + " 日"
              : recipe.body.cadence}
            调仓
          </summary>
          <pre style={{ whiteSpace: "pre-wrap" }}>
            {JSON.stringify(recipe.body, null, 2)}
          </pre>
        </details>
      )}
      {pick ? (
        <Alert message="只生成当日开仓候选，不跟踪持仓。模型必须启用且信号日晚于训练截止日。" />
      ) : (
        <>
          <Flex wrap gap={14}>
            <Form.Item name={["execution", "engine"]} label="日线回测">
              <Select
                style={{ width: 130 }}
                options={["快速", "精细"].map((value) => ({ value }))}
              />
            </Form.Item>
            {number("初始资金", "account", 1, 1e12)}
            <Form.Item
              name={["execution", "benchmark"]}
              label="基准指数"
              rules={required}
            >
              <Select
                style={{ width: 180 }}
                options={Object.entries({
                  同池等权: "同池等权",
                  "SH.000300": "沪深300",
                  "SH.000905": "中证500",
                  "SH.000852": "中证1000",
                  "SH.000001": "上证指数",
                  "SZ.399006": "创业板指",
                }).map(([value, label]) => ({ value, label }))}
              />
            </Form.Item>
            {number("买入佣金 bp", "cost", 0, 500, 0.1)}
            {number("卖出佣金 bp", "close_cost", 0, 500, 0.1)}
            {number("滑点 bp", ["execution", "slip"], 0, 500, 0.1)}
            {fine && (
              <>
                {number(
                  "最低佣金（元）",
                  ["execution", "minimum"],
                  0,
                  10000,
                  0.1,
                )}
                <Form.Item
                  label="按日期计算印花税"
                  name={["execution", "historic_tax"]}
                  valuePropName="checked"
                >
                  <Switch />
                </Form.Item>
                {manualTax &&
                  number("卖出印花税 bp", ["execution", "tax"], 0, 500, 0.1)}
                {number("过户费 bp", ["execution", "transfer"], 0, 100, 0.01)}
                {number(
                  "前日成交量上限 %",
                  ["execution", "capacity"],
                  0.01,
                  100,
                  0.1,
                )}
              </>
            )}
          </Flex>
          <Alert
            message={
              fine
                ? "研究估算 · 按前日成交量估计容量，按可比价格记账。无法还原盘口和实际分红交收。"
                : "快速模式使用可分割份额，仅收双边佣金和滑点，不限制成交量。"
            }
          />
          {search && (
            <>
              {number("留出期占比 %", ["execution", "holdout"], 10, 50)}
              <p>
                输入候选数值后按回车，最多 100
                种组合。按开发段净收益选择有成交的首名，留出段只运行一次。
              </p>
            </>
          )}
          <Form.List name="items">
            {(items, { add, remove }) => (
              <Flex vertical gap={6}>
                {items.map((item) => (
                  <Space key={item.key}>
                    <Form.Item name={[item.name, "key"]} rules={required}>
                      <Select
                        style={{ width: 160 }}
                        options={Object.entries(params)
                          .filter(
                            ([key]) =>
                              key !== "interval" ||
                              recipe?.body.cadence === "按交易日",
                          )
                          .map(([value, label]) => ({ value, label }))}
                      />
                    </Form.Item>
                    {search ? (
                      <Form.Item
                        name={[item.name, "values"]}
                        rules={[
                          { required: true },
                          {
                            validator: (_, v: string[]) =>
                              v?.every(
                                (x) => x.trim() && Number.isFinite(Number(x)),
                              )
                                ? Promise.resolve()
                                : Promise.reject("请输入数字"),
                          },
                        ]}
                      >
                        <Select
                          mode="tags"
                          tokenSeparators={[",", "，", " "]}
                          style={{ minWidth: 240 }}
                        />
                      </Form.Item>
                    ) : (
                      <Form.Item name={[item.name, "value"]} rules={required}>
                        <InputNumber />
                      </Form.Item>
                    )}
                    <Button onClick={() => remove(item.name)}>移除</Button>
                  </Space>
                ))}
                <Button
                  style={{ alignSelf: "flex-start" }}
                  onClick={() => add()}
                >
                  {search ? "添加搜索参数" : "临时覆盖参数"}
                </Button>
              </Flex>
            )}
          </Form.List>
        </>
      )}
      <Button
        type="primary"
        htmlType="submit"
        style={{ marginBlock: 14 }}
        loading={pending}
      >
        {pick ? "生成选股结果" : search ? "运行优化" : "运行回测"}
      </Button>
    </Form>
  );
}
