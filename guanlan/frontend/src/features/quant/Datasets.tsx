import { Button, Form, Input, Select, Table } from "antd";
import { required } from "./Fields";

export type Dataset = {
  id: number;
  name: string;
  body: {
    name: string;
    days: number;
    end?: string;
    rules: { include_bj: boolean; amount: number };
    learning: {
      features: string[];
      segments?: object;
      target: string;
      horizon: number;
    };
  };
};
/** 数据集独立版本只覆盖样本与分段字段，保留当前学习器与超参数。 */
export function DatasetPicker({
  items,
  editing,
  onLoad,
}: {
  items: Dataset[];
  editing: boolean;
  onLoad: (fixed: boolean) => void;
}) {
  const form = Form.useFormInstance();
  const load = (item: Dataset) => {
    const { name, end, days, rules, learning } = item.body;
    form.setFieldsValue({
      ...(editing ? { name } : {}),
      days,
      end: end ?? undefined,
      rules,
      learning: { ...learning, segments: learning.segments ?? undefined },
    });
    onLoad(!!learning.segments);
  };
  if (!editing)
    return (
      <Select
        style={{ width: 320 }}
        aria-label="载入数据集"
        placeholder="载入已保存的数据集"
        showSearch
        optionFilterProp="label"
        value={undefined}
        options={items.map((x) => ({
          value: x.id,
          label:
            x.name +
            " #" +
            x.id +
            " · " +
            x.body.learning.features.length +
            " 个因子",
        }))}
        onChange={(id) => load(items.find((x) => x.id === id)!)}
      />
    );
  return (
    <>
      <Form.Item
        name="name"
        label="数据集名称"
        rules={required}
        extra="保存股票池、数据窗口、因子、预测标签、预处理与分段。训练时读取本地数据，同名保存会新增版本。"
      >
        <Input maxLength={48} />
      </Form.Item>
    </>
  );
}

/** 选中版本只作为新版本的初始值。 */
export function DatasetList({
  items,
  edit,
}: {
  items: Dataset[];
  edit: (item: Dataset) => void;
}) {
  return (
    <Table
      size="small"
      rowKey="id"
      dataSource={items}
      pagination={{ pageSize: 5, hideOnSinglePage: true }}
      scroll={{ x: 740 }}
      columns={[
        { title: "数据集版本", render: (_, x) => x.name + " #" + x.id },
        {
          title: "股票池",
          render: (_, x) => (x.body.rules.include_bj ? "沪深京" : "沪深"),
        },
        { title: "历史交易日", render: (_, x) => x.body.days },
        { title: "截止日", render: (_, x) => x.body.end ?? "最新收盘日" },
        {
          title: "特征数",
          render: (_, x) => x.body.learning.features.length,
        },
        {
          title: "分段",
          render: (_, x) => (x.body.learning.segments ? "固定" : "滚动"),
        },
        {
          title: "操作",
          render: (_, x) => <Button onClick={() => edit(x)}>编辑</Button>,
        },
      ]}
    />
  );
}
