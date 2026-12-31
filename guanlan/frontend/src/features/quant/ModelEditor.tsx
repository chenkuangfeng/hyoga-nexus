import { useState } from "react";
import {
  Alert,
  App,
  Button,
  Collapse,
  Flex,
  Form,
  Input,
  InputNumber,
  Select,
  Space,
  Switch,
} from "antd";
import { request } from "../../api";
import { target } from "./Signals";
import type { Dataset } from "./Datasets";
import { required } from "./Fields";
import { WorkflowYaml } from "./WorkflowYaml";

export const modes = {
  unified: "统一训练",
  stock: "按股票训练",
  industry: "按行业训练",
};
export const scopes = {
  all: "跟随数据集",
  watch: "我的自选股",
  symbols: "指定股票",
  industry: "指定行业",
  concept: "指定概念板块",
};
type Batch = {
  mode: keyof typeof modes;
  scope: keyof typeof scopes;
  dataset_id: number;
  description: string;
  values: string[];
  skip_short: boolean;
  follow_watch: boolean;
};
export type Definition = {
  name: string;
  interval_days: number;
  params: {
    learning: {
      algorithm: string;
      batch: Batch;
      series: string;
      features: string[];
      target: string;
      horizon: number;
    };
  };
};
const options = (labels: Record<string, string>) =>
  Object.entries(labels).map(([value, label]) => ({ value, label }));
/** 只编辑拟合参数，股票池、标签和时间分段固定到数据集版本。 */
export function ModelEditor({
  datasets,
  item,
  dataset,
  onSaved,
}: {
  datasets: Dataset[];
  item?: Definition;
  dataset?: Dataset;
  onSaved: (job?: number) => void;
}) {
  const [form] = Form.useForm();
  const [busy, setBusy] = useState(false);
  const { message } = App.useApp();
  const id = Form.useWatch(["batch", "dataset_id"], form);
  const data = datasets.find((d) => d.id === id)?.body;
  const scope = Form.useWatch(["batch", "scope"], form);
  const algorithm = Form.useWatch("algorithm", form);
  const interval = Form.useWatch("interval", form);
  const fixed = !!(data?.end || data?.learning.segments);
  const defaults = {
    algorithm: "LightGBM",
    trees: 48,
    learning_rate: 0.1,
    num_leaves: 31,
    depth: 4,
    alpha: 1,
    max_age: 0,
    interval: item?.interval_days ?? 0,
    name: item?.name,
    batch: {
      dataset_id: dataset?.id,
      mode: "unified",
      scope: "all",
      values: [],
      skip_short: true,
      follow_watch: true,
    },
    ...item?.params.learning,
  };
  async function save(train: boolean) {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    setBusy(true);
    try {
      const result = await request<{ id?: number }>(
        "quant/definitions?edit=" + !!item + "&train=" + train,
        "POST",
        {
          ...v,
          interval: fixed ? 0 : v.interval,
          batch: { ...v.batch, values: v.batch.values ?? [] },
        },
      );
      message.success(train ? "模型已保存，训练已入队" : "模型已保存");
      onSaved(result?.id);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const param = (
    name: string,
    label: string,
    min: number,
    max: number,
    step = 1,
  ) => (
    <Form.Item name={name} label={label} rules={required}>
      <InputNumber min={min} max={max} step={step} />
    </Form.Item>
  );
  return (
    <Form form={form} layout="vertical" initialValues={defaults}>
      <Flex gap={16} wrap>
        <Form.Item
          name="name"
          label="模型名称"
          rules={[
            {
              required: true,
              pattern: /^[\p{L}\p{N}_-]{1,32}$/u,
              message: "使用中英文、数字、下划线或短横线，最多32字",
            },
          ]}
        >
          <Input disabled={!!item} style={{ width: 240 }} />
        </Form.Item>
        <Form.Item
          label="关联数据集"
          name={["batch", "dataset_id"]}
          rules={required}
        >
          <Select
            style={{ width: 310 }}
            showSearch
            optionFilterProp="label"
            placeholder="选择已保存的数据集版本"
            options={datasets.map((d) => ({
              value: d.id,
              label: d.name + " #" + d.id,
            }))}
            onChange={() => form.setFieldValue("interval", 0)}
          />
        </Form.Item>
      </Flex>
      {!datasets.length && <Alert message="请先在数据集页面保存一个数据集。" />}
      {data && (
        <Alert
          message={[
            data.rules.include_bj ? "沪深京" : "沪深",
            ...(data.pool?.indices ?? []),
            ...(data.pool?.symbols.length
              ? [data.pool.symbols.length + " 只指定证券"]
              : []),
            data.days + " 个交易日",
            data.learning.features.length + " 个特征",
            "T+" + data.learning.horizon + " " + target(data.learning.target),
            data.learning.segments ? "固定分段" : "滚动分段",
            data.end ?? "最新收盘日",
          ].join(" · ")}
          description={data.description}
        />
      )}
      <Flex gap={16} wrap style={{ marginTop: 18 }}>
        <Form.Item
          label="算法"
          name="algorithm"
          rules={[
            {
              validator: (_, v) =>
                v === "Ridge" && data?.learning.target === "up"
                  ? Promise.reject(new Error("上涨概率需分类算法"))
                  : Promise.resolve(),
            },
          ]}
        >
          <Select
            style={{ width: 155 }}
            options={["LightGBM", "Ridge", "CatBoost", "XGBoost"].map(
              (value) => ({
                value,
                disabled: value === "Ridge" && data?.learning.target === "up",
              }),
            )}
          />
        </Form.Item>
        <Form.Item label="训练方式" name={["batch", "mode"]}>
          <Select style={{ width: 165 }} options={options(modes)} />
        </Form.Item>
        <Form.Item label="训练范围" name={["batch", "scope"]}>
          <Select
            style={{ width: 175 }}
            options={options(scopes)}
            onChange={() => form.setFieldValue(["batch", "values"], [])}
          />
        </Form.Item>
        {scope === "watch" && (
          <Form.Item
            label="每次训练同步新增和移除的自选股"
            name={["batch", "follow_watch"]}
            valuePropName="checked"
          >
            <Switch />
          </Form.Item>
        )}
        <Form.Item
          label="跳过样本不足的组"
          name={["batch", "skip_short"]}
          valuePropName="checked"
        >
          <Switch />
        </Form.Item>
      </Flex>
      {scope && scope !== "watch" && scope !== "all" && (
        <Form.Item
          name={["batch", "values"]}
          label={scope === "symbols" ? "证券代码" : "成分名称"}
          rules={required}
        >
          <Select
            mode="tags"
            tokenSeparators={[" ", ",", "，", "\n"]}
            placeholder={
              scope === "symbols"
                ? "SH.600000、SZ.000001，空格分隔"
                : "输入本地成分表名称后按回车"
            }
          />
        </Form.Item>
      )}
      <Form.Item name={["batch", "description"]} label="模型说明">
        <Input maxLength={200} />
      </Form.Item>
      <Collapse
        items={[
          {
            key: "params",
            forceRender: true,
            label: "高级参数",
            children: (
              <Flex gap={18} wrap>
                {algorithm === "Ridge" ? (
                  param("alpha", "正则强度", 0.0001, 10000, 0.1)
                ) : (
                  <>
                    {param("learning_rate", "学习率", 0.0001, 1, 0.01)}
                    {param("trees", "树数量 num_boost_round", 5, 500)}
                    {param("depth", "最大深度", 2, 12)}
                    {algorithm === "LightGBM" &&
                      param("num_leaves", "叶子数", 2, 256)}
                  </>
                )}
                {param("max_age", "有效天数 · 0 不限", 0, 3650)}
                {data && (
                  <WorkflowYaml
                    form={form}
                    keys={data.learning.features}
                    setFixed={() => {}}
                    dataset={data}
                  />
                )}
              </Flex>
            ),
          },
        ]}
      />
      <Flex align="center" gap={12} wrap style={{ marginTop: 18 }}>
        <Form.Item
          name="interval"
          label="定期训练间隔（交易日）"
          rules={required}
        >
          <InputNumber disabled={fixed} min={0} max={365} precision={0} />
        </Form.Item>
        <span>
          {fixed
            ? "固定截止日或固定分段仅支持手动训练"
            : interval
              ? "收盘后自动入队，训练后手动审核"
              : "0 表示手动训练"}
        </span>
      </Flex>
      <Space>
        <Button disabled={busy} onClick={() => save(false)}>
          保存
        </Button>
        <Button type="primary" loading={busy} onClick={() => save(true)}>
          保存并训练
        </Button>
      </Space>
    </Form>
  );
}
