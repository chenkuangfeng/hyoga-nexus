import { target, type TargetSpec } from "./targets";
export { target } from "./targets";
import {
  Drawer,
  App,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Select,
  Space,
  Table,
  Alert,
  Checkbox,
} from "antd";
import { useQuery, useMutation } from "@tanstack/react-query";
import { request } from "../../api";
import { useState } from "react";

export type Model = {
  id: number;
  scope: string;
  active: boolean;
  parent?: number;
  through: string;
  learning?: TargetSpec & {
    target: string;
    horizon: number;
    algorithm: string;
    features: string[];
  };
};
export type Scene = {
  name: string;
  scope: string;
  topk: number;
  automatic: boolean;
  contract: TargetSpec;
};
export type Signal = {
  version: number;
  day: string;
  contract: Scene["contract"];
  values: Record<
    string,
    {
      base: number;
      total: number;
      personal?: number;
      group?: string;
      probabilities?: number[];
      risk?: number;
    }
  >;
};
export const series = (s: string) => s.replace(/^market:/, "");
export const versions = (models: Model[]) =>
  models
    .filter((m) => m.learning)
    .map((m) => ({
      value: m.id,
      label:
        series(m.scope) +
        " #" +
        m.id +
        " · T+" +
        m.learning!.horizon +
        " " +
        target(m.learning!),
    }));
/** 显示实际负责推理的分组，数值以标签单位显示。 */
export function SignalTable({ data }: { data: Signal }) {
  const kind = data.contract.target;
  const classes =
    kind === "direction"
      ? ["下跌", "震荡", "上涨"]
      : kind === "barrier"
        ? ["先止损", "到期", "先止盈"]
        : [];
  const risk = ["adverse", "volatility"].includes(kind);
  const pct = (x: number) => (100 * x).toFixed(3) + "%";
  return (
    <Card
      size="small"
      title={
        data.day +
        " · 模型 #" +
        data.version +
        " · T+" +
        data.contract.horizon +
        " " +
        target(data.contract)
      }
    >
      <Table
        size="small"
        rowKey="symbol"
        scroll={{ x: classes.length ? 790 : 480 }}
        dataSource={Object.entries(data.values)
          .map(([symbol, v]) => ({ symbol, ...v }))
          .sort((a, b) => b.total - a.total)}
        columns={[
          { title: "排名", render: (_, r, i) => i + 1 },
          { title: "证券", dataIndex: "symbol" },
          {
            title: "预测分组",
            render: (_, r) =>
              r.group ?? (r.personal ? "个股 #" + r.personal : "统一"),
          },
          ...classes.map((title, i) => ({
            title: title + "概率",
            render: (_: unknown, r: { probabilities?: number[] }) =>
              r.probabilities ? pct(r.probabilities[i]) : "—",
          })),
          {
            title: risk
              ? "风险幅度 ↓"
              : classes.length
                ? "正负概率差"
                : "最终信号",
            render: (_, r) => pct(r.risk ?? r.total),
          },
        ]}
      />
    </Card>
  );
}
/** 研究场景仅订阅同系列、同口径的已生成信号。 */
export function Scenes({
  items,
  models,
  refresh,
}: {
  items: Scene[];
  models: Model[];
  refresh: () => void;
}) {
  const [editing, setEditing] = useState<Partial<Scene>>();
  const [name, select] = useState("");
  const { message } = App.useApp();
  const result = useQuery({
    queryKey: ["quant", "scene", name],
    enabled: !!name,
    queryFn: () =>
      request<{ result: Signal } | null>(
        "quant/scenes?name=" + encodeURIComponent(name),
      ),
    refetchInterval: 15000,
  });
  const save = useMutation({
    mutationFn: (v: {
      name: string;
      version: number;
      topk: number;
      automatic?: boolean;
    }) =>
      request(
        "quant/scenes?" +
          new URLSearchParams({
            name: v.name,
            version: String(v.version),
            topk: String(v.topk),
            automatic: String(!!v.automatic),
          }),
        "POST",
      ),
    onError: (e) => message.error(e.message),
    onSuccess: (_, v) => {
      refresh();
      if (name === v.name.trim()) result.refetch();
      setEditing(undefined);
    },
  });
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Button type="primary" onClick={() => setEditing({})}>
        新建订阅
      </Button>
      <Drawer
        destroyOnHidden
        open={!!editing}
        title={editing?.name ? "编辑订阅" : "新建订阅"}
        onClose={() => setEditing(undefined)}
      >
        <Alert message="场景仅在量化研究内使用。先审核模型并生成信号，再按系列订阅。目标或市场改变时需重新绑定。" />
        <Form
          layout="vertical"
          initialValues={{
            topk: 10,
            ...editing,
            version: models.find((m) => m.active && m.scope === editing?.scope)
              ?.id,
          }}
          onFinish={(v) => save.mutate(v)}
        >
          <Form.Item
            name="name"
            label="场景"
            rules={[{ required: true, whitespace: true }]}
          >
            <Input maxLength={48} placeholder="例如 短线观察" />
          </Form.Item>
          <Form.Item
            name="version"
            label="信号来源"
            rules={[{ required: true }]}
          >
            <Select
              style={{ width: 260 }}
              options={versions(models.filter((m) => m.active))}
            />
          </Form.Item>
          <Form.Item name="topk" label="前 K 名" rules={[{ required: true }]}>
            <InputNumber min={1} max={500} precision={0} />
          </Form.Item>
          <Form.Item name="automatic" valuePropName="checked">
            <Checkbox>交易日盘后自动生成</Checkbox>
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            保存或更新同名场景
          </Button>
        </Form>
      </Drawer>
      <Table
        rowKey="name"
        size="small"
        dataSource={items}
        columns={[
          { title: "场景", dataIndex: "name" },
          { title: "系列", render: (_, r) => series(r.scope) },
          {
            title: "目标",
            render: (_, r) =>
              "T+" + r.contract.horizon + " " + target(r.contract),
          },
          { title: "数量", dataIndex: "topk" },
          {
            title: "推理",
            render: (_, r) => (r.automatic ? "盘后自动" : "手动"),
          },
          {
            title: "操作",
            render: (_, r) => (
              <Space>
                <Button onClick={() => setEditing(r)}>编辑</Button>
                <Button onClick={() => select(r.name)}>查看信号</Button>
              </Space>
            ),
          },
        ]}
      />
      <Drawer
        width="90vw"
        title={name}
        open={!!name}
        onClose={() => select("")}
      >
        {name &&
          (result.data ? (
            <SignalTable data={result.data.result} />
          ) : (
            <Alert
              message={
                result.error
                  ? "读取失败"
                  : result.isLoading
                    ? "正在读取"
                    : "暂无匹配当前版本的信号"
              }
            />
          ))}
      </Drawer>
    </Space>
  );
}
