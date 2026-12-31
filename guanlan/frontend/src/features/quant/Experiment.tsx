import { useFactorLabel } from "./FactorLabels";
import { DatasetPicker, type Dataset } from "./Datasets";
import { number, required } from "./Fields";
import { TrainingFields } from "./TrainingFields";
import {
  Alert,
  App,
  Button,
  Card,
  Flex,
  Form,
  Input,
  InputNumber,
  Select,
  Switch,
} from "antd";
import { WorkflowYaml } from "./WorkflowYaml";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { request } from "../../api";
import { versions, type Model } from "./Signals";

export const types = {
  strategy: "策略回测",
  pick: "策略选股",
  search: "参数优化",
  market: "模型训练",
  personal: "个股训练",
  factor: "因子检验",
  diagnostic: "特征诊断",
  study: "因子对比",
  mine: "候选挖掘",
  monitor: "因子监控",
  replay: "规则回测",
  optimize: "策略优化",
  portfolio: "信号回测",
  signal: "生成信号",
};
export type Kind = keyof typeof types;
export type Plan = {
  name: string;
  interval_days: number;
  next_run?: string;
  params: Record<string, unknown>;
};
type Props = {
  dataset?: boolean;
  datasets?: Dataset[];
  kind: Kind;
  models: Model[];
  plan?: Plan;
  plans: Plan[];
  base: string[];
  keys: string[];
  factor: string;
  initial: object;
  pending: boolean;
  submit: (v: object) => void;
  refresh: () => void;
};
/** 数据集、学习器和组合参数各自成组，切换任务重新挂载，避免隐藏参数串入下一次实验。 */
export function Experiment({
  dataset = false,
  datasets = [],
  kind,
  base,
  keys,
  models,
  plan,
  plans,
  initial,
  pending,
  submit,
  refresh,
  factor,
}: Props) {
  const label = useFactorLabel();
  const [fixed, setFixed] = useState(
    !!(initial as { learning?: { segments?: object } }).learning?.segments,
  );
  const [form] = Form.useForm();
  const primary = Form.useWatch("factor", form);
  const single = kind === "factor" && primary?.startsWith("dragon.");
  const extra = Form.useWatch("event_factor", form);
  const event = single || extra;
  const { message } = App.useApp();
  const [name, setName] = useState(plan?.name ?? "");
  const [interval, setIntervalDays] = useState(plan?.interval_days ?? 0);

  const train = kind === "market",
    rules = kind === "optimize" || kind === "replay",
    input = train || rules || kind === "factor";
  const save = useMutation({
    mutationFn: (v: object) =>
      request(
        "quant/plans?name=" +
          encodeURIComponent(name) +
          "&interval=" +
          interval,
        "POST",
        { ...v, end: (v as { end?: string }).end || null, kind },
      ),
    onSuccess: () => {
      message.success("训练方案已保存");
      refresh();
    },
    onError: (e) => message.error(e.message),
  });
  const createDataset = useMutation({
    mutationFn: (values: object) =>
      request<{ id: number }>("quant/datasets", "POST", values),
    onSuccess: (r) => {
      message.success("数据集已保存 #" + r?.id);
      refresh();
    },
    onError: (e) => message.error(e.message),
  });
  const defaults = {
    days: train ? 300 : 120,
    cost: 10,
    account: 1000000,
    n_drop: 2,
    close_cost: 10,
    stop: 0,
    factor,
    horizon: 5,
    groups: 5,
    preprocess: "原始",
    event_market: "SH",
    rules: {
      amount: 10000,
      include_bj: false,
      breakout: true,
      pullback: true,
      volume_ratio: 2,
      shrink: 0.8,
      limit: 10,
      per_sector: 2,
    },
    learning: {
      series: "通用",
      max_age: 0,
      features: base,
      transform: "原始",
      missing: "剔除",
      horizon: 5,
      target: "excess",
      algorithm: "LightGBM",
      learning_rate: 0.1,
      num_leaves: 31,
      trees: 48,
      depth: 4,
      alpha: 1,
      folds: 3,
      train_pct: 50,
    },
    ...initial,
  };
  return (
    <Form
      layout="vertical"
      form={form}
      initialValues={defaults}
      onFinish={(v) =>
        (dataset ? createDataset.mutate : submit)({ ...v, end: v.end || null })
      }
    >
      <Flex vertical gap={12}>
        {dataset && (
          <DatasetPicker editing items={datasets} onLoad={setFixed} />
        )}
        {train && !dataset && (
          <Flex wrap gap={8} align="center">
            <Select
              style={{ width: 260 }}
              aria-label="载入方案"
              placeholder="载入已保存的训练方案"
              options={plans.map((p) => ({
                value: p.name,
                label: p.name + (p.next_run ? " · 下次 " + p.next_run : ""),
              }))}
              onChange={(v) => {
                const p = plans.find((p) => p.name === v)!;
                setFixed(
                  !!(p.params.learning as { segments?: object }).segments,
                );
                form.setFieldsValue(p.params);
                setName(p.name);
                setIntervalDays(p.interval_days);
              }}
            />
            <WorkflowYaml
              form={form}
              keys={keys}
              setFixed={(v) => {
                setFixed(v);
                if (v) setIntervalDays(0);
              }}
            />
            <Input
              style={{ width: 180 }}
              placeholder="方案名称"
              value={name}
              maxLength={48}
              onChange={(e) => setName(e.target.value)}
            />
            <InputNumber
              disabled={fixed}
              aria-label="重训间隔"
              addonBefore="每"
              addonAfter="天重训 · 0 关闭"
              min={0}
              max={365}
              precision={0}
              value={interval}
              onChange={(v) => setIntervalDays(v ?? 0)}
            />
            <Button
              disabled={!name.trim()}
              loading={save.isPending}
              onClick={() =>
                form.validateFields().then(
                  (v) => save.mutate(v),
                  () => {},
                )
              }
            >
              保存或更新同名方案
            </Button>
          </Flex>
        )}
        {input && (
          <Card
            size="small"
            title={
              dataset ? "股票池与历史窗口" : train ? "训练样本" : "样本范围"
            }
            extra={
              train && !dataset && datasets.length ? (
                <DatasetPicker
                  editing={false}
                  items={datasets}
                  onLoad={(v) => {
                    setFixed(v);
                    if (v) setIntervalDays(0);
                  }}
                />
              ) : null
            }
          >
            <Flex gap={18} wrap>
              {!single && (
                <>
                  {" "}
                  <Form.Item
                    name={["rules", "include_bj"]}
                    label="沪深 A 股"
                    valuePropName="checked"
                  >
                    <Switch
                      checkedChildren="含北交所"
                      unCheckedChildren="不含北交所"
                    />
                  </Form.Item>
                  {number(
                    "20 日均成交额下限（万元）",
                    ["rules", "amount"],
                    0,
                    10000000,
                  )}
                </>
              )}{" "}
              {number(
                "历史交易日",
                "days",
                train ? 85 : 45,
                event ? 310 : 1260,
              )}
              <Form.Item name="end" label="截至 · 留空取最新收盘日">
                <Input type="date" />
              </Form.Item>
            </Flex>
          </Card>
        )}
        {train && (
          <TrainingFields
            dataset={dataset}
            fixed={fixed}
            setFixed={(v) => {
              setFixed(v);
              if (v) setIntervalDays(0);
            }}
          />
        )}
        {kind === "factor" && (
          <Flex gap={16} wrap>
            {event ? (
              <Alert
                message={
                  single
                    ? "仅使用已结算上榜样本，T+2 收益，固定五组，最多 310 日。"
                    : "按已结算上榜样本检验 T+2 收益，固定五组，通用与事件因子等权合成。"
                }
              />
            ) : (
              <>
                {number("通用预测周期", "horizon", 1, 60)}
                {number("分层组数", "groups", 2, 20)}
                <Form.Item name="preprocess" label="通用因子处理">
                  <Select
                    style={{ width: 140 }}
                    options={[
                      "原始",
                      "MAD",
                      "标准化",
                      "行业中性",
                      "市值中性",
                    ].map((value) => ({
                      value,
                    }))}
                  />
                </Form.Item>
                <Form.Item name="peer" label="相关性对照">
                  <Select
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    popupMatchSelectWidth={470}
                    style={{ width: 170 }}
                    options={keys
                      .filter((k) => !k.startsWith("dragon."))
                      .map(label)}
                  />
                </Form.Item>
              </>
            )}
            <Form.Item name="factor" label="研究因子" rules={required}>
              <Select
                showSearch
                optionFilterProp="label"
                popupMatchSelectWidth={470}
                style={{ width: 310 }}
                onChange={() => form.setFieldValue("event_factor", undefined)}
                options={keys
                  .filter((k) => !k.startsWith("dragon.F"))
                  .map(label)}
              />
            </Form.Item>
            {!single && (
              <Form.Item
                name="event_factor"
                label="联合检验 · 可选龙虎榜因子（最多 310 日）"
              >
                <Select
                  showSearch
                  optionFilterProp="label"
                  popupMatchSelectWidth={470}
                  allowClear
                  style={{ width: 280 }}
                  options={keys
                    .filter(
                      (k) =>
                        k.startsWith("dragon.") && !k.startsWith("dragon.F"),
                    )
                    .map(label)}
                />
              </Form.Item>
            )}
            {event && (
              <Form.Item label="事件市场" name="event_market">
                <Select
                  options={["SH", "SZ", "BJ"].map((value, i) => ({
                    value,
                    label: ["沪市", "深市", "北交所"][i],
                  }))}
                />
              </Form.Item>
            )}
          </Flex>
        )}
        {!input && (
          <>
            <Alert
              message={
                kind === "signal"
                  ? "仅使用已审核模型，信号日须晚于训练截止日。"
                  : kind === "personal"
                    ? "请选择基础 20 项特征、五日超额收益的已启用父版本。"
                    : "TopkDropoutStrategy 使用冻结的样本外预测，收盘排名，次日开盘先卖后买。持仓期末按收盘估值。"
              }
            />
            <Flex gap={18} wrap>
              <Form.Item name="version" label="模型版本" rules={required}>
                <Select
                  style={{ width: 320 }}
                  options={versions(
                    models.filter((m) => kind === "portfolio" || m.active),
                  )}
                />
              </Form.Item>
              {kind === "personal" && (
                <Form.Item
                  name="symbol"
                  label="证券代码"
                  rules={[{ required: true, pattern: /^(SH|SZ|BJ)\.\d{6}$/ }]}
                >
                  <Input placeholder="SH.600000" />
                </Form.Item>
              )}
              {kind === "signal" && (
                <Form.Item name="end" label="信号截至日">
                  <Input type="date" />
                </Form.Item>
              )}
            </Flex>
          </>
        )}
        {(rules || kind === "portfolio") && (
          <Card
            size="small"
            extra={
              rules ? undefined : (
                <WorkflowYaml
                  backtest
                  form={form}
                  keys={keys}
                  setFixed={setFixed}
                />
              )
            }
            title={rules ? "组合与交易成本" : "组合配置 · port_analysis_config"}
          >
            <Flex gap={16} wrap>
              {rules && (
                <>
                  <Form.Item
                    name={["rules", "breakout"]}
                    valuePropName="checked"
                    label="放量突破"
                  >
                    <Switch />
                  </Form.Item>
                  {number(
                    "突破量比下限",
                    ["rules", "volume_ratio"],
                    1,
                    20,
                    0.1,
                  )}
                  <Form.Item
                    name={["rules", "pullback"]}
                    valuePropName="checked"
                    label="缩量回调"
                  >
                    <Switch />
                  </Form.Item>
                  {number("回调量比上限", ["rules", "shrink"], 0.01, 1, 0.05)}
                  {number("行业上限", ["rules", "per_sector"], 1, 50)}
                </>
              )}
              {number("目标持仓数 topk", ["rules", "limit"], 1, 50)}
              {rules ? (
                number("单边成本（基点）", "cost", 0, 500, 0.5)
              ) : (
                <>
                  {number("每日最多替换 n_drop", "n_drop", 0, 50)}
                  {number("初始资金 account", "account", 1, 1e12)}
                  {number("买入成本（基点）", "cost", 0, 500, 0.5)}
                  {number("卖出成本（基点）", "close_cost", 0, 500, 0.5)}
                  {number("组合回撤清仓线 % · 0 关闭", "stop", 0, 100, 0.5)}
                  <Form.Item
                    label="参数对比 · 可追加 5 组 topk / n_drop"
                    name="grid"
                  >
                    <Select
                      mode="multiple"
                      maxCount={5}
                      style={{ minWidth: 230 }}
                      options={[5, 10, 20, 30, 50].flatMap((k) =>
                        [1, 2, 5].map((n) => ({ value: k + "/" + n })),
                      )}
                    />
                  </Form.Item>
                </>
              )}
            </Flex>
          </Card>
        )}
        <div>
          <Button
            type="primary"
            loading={pending || createDataset.isPending}
            htmlType="submit"
          >
            {dataset ? "保存数据集版本" : "提交实验 · " + types[kind]}
          </Button>
        </div>
      </Flex>
    </Form>
  );
}
