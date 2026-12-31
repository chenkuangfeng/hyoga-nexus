import {
  Button,
  Flex,
  Form,
  Input,
  InputNumber,
  Select,
  Space,
  Table,
  Typography,
  Alert,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import { request } from "../../api";
import { FeaturePicker } from "./FeaturePicker";
import { shortName } from "./featureCatalog";
import { required } from "./Fields";
import type { Recipe } from "./Recipes";
import type { FactorInfo } from "./FactorLabels";
import type { Job } from "./Output";
import { JobList } from "./JobList";

type Draft = Pick<Recipe["body"], "name" | "features" | "scenario" | "weights">;
/** Qlib 使用注册表顺序，方向按本地 ROC、VMA 的历史值除以当前值定义。 */
export function presets(factors: Record<string, FactorInfo>): Draft[] {
  const example = (
    name: string,
    scenario: string,
    values: Record<string, number>,
  ): Draft => ({
    name,
    scenario,
    features: Object.keys(values),
    weights: Object.entries(values).map(([field, weight]) => ({
      field,
      weight,
    })),
  });
  return [
    ...["Qlib Alpha158", "Qlib Alpha360"].map((name) => ({
      name,
      scenario: name.endsWith("158")
        ? "通用量价统计特征训练"
        : "原始量价时序训练",
      features: Object.keys(factors).filter((k) => factors[k].group === name),
      weights: [],
    })),
    example("短线资金动量", "观察近五日资金流入与放量，控制波动", {
      "FLOW.NET5": 3,
      "FLOW.net_ratio": 1,
      VMA5: -2,
      ROC5: -1,
      STD20: -1,
    }),
    example("趋势突破", "观察区间高位、趋势方向与稳定度", {
      RSV20: 2,
      BETA20: 2,
      RSQR20: 1,
      VMA5: -1,
    }),
    example("超跌反弹", "观察短期回落与区间低位", {
      ROC5: 2,
      ROC20: 1,
      RSV20: -2,
    }),
    example("价值成长", "结合估值、盈利能力和收入增长", {
      "VAL.pb": -1,
      "FIN.roe": 2,
      "FIN.revenue_yoy": 1,
      "FIN.profit_yoy": 1,
    }),
    example("低波动防御", "观察中短期价格离散程度与股息率", {
      STD20: -2,
      STD60: -1,
      "VAL.dividend_yield": 1,
    }),
  ].filter((t) => t.features.length && t.features.every((k) => k in factors));
}

/** 模板先载入草稿，确认后才新增版本。事件数据沿用单因子事件检验。 */
export function SetList({
  rows,
  factors,
  edit,
  analyze,
  history,
  event,
}: {
  rows: Recipe[];
  factors: Record<string, FactorInfo>;
  edit: (draft?: Draft, recipe?: Recipe) => void;
  analyze: (r: Recipe) => void;
  history: (r: Recipe) => void;
  event: (key: string) => void;
}) {
  return (
    <Flex vertical gap={12}>
      <Typography.Text strong>内置模板 · 点击后可修改并保存</Typography.Text>
      <Space wrap>
        {presets(factors).map((t) => (
          <Button key={t.name} title={t.scenario} onClick={() => edit(t)}>
            {t.name} · {t.features.length}
          </Button>
        ))}
        <Select
          style={{ width: 260 }}
          placeholder="龙虎榜游资 · 选择事件检验"
          value={undefined}
          onChange={event}
          options={["dragon.A01", "dragon.A02", "dragon.A03"]
            .filter((k) => factors[k])
            .map((value) => ({ value, label: factors[value].description }))}
        />
      </Space>
      <Typography.Paragraph copyable>
        请用观澜因子技能设计一个持有 3 至 5
        天的短线组合，关注资金流入、低位放量，检查相关性并解释权重，先不保存。
      </Typography.Paragraph>
      <Table
        rowKey="id"
        size="small"
        scroll={{ x: 850 }}
        dataSource={rows.filter((r) => r.kind === "因子组合")}
        columns={[
          { title: "组合版本", render: (_, r) => r.name + " #" + r.id },
          { title: "适用场景", render: (_, r) => r.body.scenario || "未填写" },
          { title: "因子数", render: (_, r) => r.body.features.length },
          {
            title: "策略权重",
            render: (_, r) =>
              r.body.features.length > 60
                ? "仅训练与诊断"
                : r.body.weights?.length
                  ? "自定义"
                  : "等权",
          },
          {
            title: "操作",
            render: (_, r) => (
              <Space>
                <Button onClick={() => edit(undefined, r)}>编辑</Button>
                <Button onClick={() => analyze(r)}>
                  {r.body.features.length > 12 ? "诊断" : "分析"}
                </Button>
                <Button onClick={() => history(r)}>分析记录</Button>
              </Space>
            ),
          },
        ]}
      />
    </Flex>
  );
}

/** 列移除时同步清理旧权重，训练不消费权重。 */
export function SetFields() {
  const form = Form.useFormInstance();
  const keys: string[] = Form.useWatch("features", form) ?? [];
  return (
    <>
      <Form.Item label="适用场景" name="scenario">
        <Input maxLength={120} placeholder="研究目的、适用市场和预期持有周期" />
      </Form.Item>
      <Form.Item
        name="features"
        label="因子列表 · 训练时按此顺序载入"
        rules={required}
      >
        <FeaturePicker
          onChange={(ids) => {
            const weights: Draft["weights"] =
              form.getFieldValue("weights") ?? [];
            form.setFieldValue(
              "weights",
              weights.filter((w) => ids.includes(w.field)),
            );
          }}
        />
      </Form.Item>
      {keys.length > 60 ? (
        <Alert message="超过 60 列，仅用于训练和特征诊断。" />
      ) : (
        <Form.Item
          label="策略打分权重 · 负数反向，默认 1，模型训练只使用列"
          name="weights"
        >
          <Weights ids={keys} />
        </Form.Item>
      )}
    </>
  );
}
function Weights({
  ids,
  value = [],
  onChange,
}: {
  ids: string[];
  value?: Draft["weights"];
  onChange?: (w: Draft["weights"]) => void;
}) {
  return (
    <Table
      size="small"
      rowKey="field"
      pagination={{ pageSize: 8, hideOnSinglePage: true }}
      dataSource={ids.map((field) => ({
        field,
        weight: value.find((w) => w.field === field)?.weight ?? 1,
      }))}
      columns={[
        { title: "因子", render: (_, r) => shortName(r.field) },
        {
          title: "权重",
          render: (_, r) => (
            <InputNumber
              aria-label={shortName(r.field) + " 权重"}
              min={-1000}
              max={1000}
              value={r.weight}
              onChange={(weight) =>
                onChange?.([
                  ...value.filter((w) => w.field !== r.field),
                  { field: r.field, weight: weight ?? 1 },
                ])
              }
            />
          ),
        },
      ]}
    />
  );
}

/** 只读取所选版本的报告，独立于研究任务的最近记录上限。 */
export function SetHistory({
  version,
  show,
}: {
  version: number;
  show: (id: number) => void;
}) {
  const runs = useQuery({
    queryKey: ["quant", "sets", version],
    queryFn: () => request<Job[]>("quant/sets/" + version + "/runs"),
    refetchInterval: 10000,
  });
  if (runs.error) return <Alert type="error" message="读取组合分析失败" />;
  return (
    <JobList
      jobs={runs.data ?? []}
      setSelected={show}
      refresh={() => runs.refetch()}
    />
  );
}
