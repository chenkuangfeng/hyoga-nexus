import { DatasetCoverage } from "./DatasetCoverage";
import { Tabs } from "antd";
import { useState } from "react";
import { request } from "../../api";
import { ModelEditor } from "./ModelEditor";
import { target } from "./Signals";
import { App, Drawer, Flex, Space, Button, Form, Input, Table } from "antd";
import { UniverseFields, poolLabel, type Pool } from "./UniverseFields";
import { required } from "./Fields";

export type Dataset = {
  id: number;
  preview_id?: number;
  preview_state?: string;
  flagged?: number;
  name: string;
  body: {
    name: string;
    days: number;
    description?: string;
    pool?: Pool;
    end?: string;
    rules: { include_bj: boolean; amount: number };
    learning: import("./targets").TargetSpec & {
      features: string[];
      segments?: object;
      target: string;
      horizon: number;
    };
  };
};
/** 训练时仅读取这些冻结字段，不再复制到模型编辑器。 */
export function DatasetFields() {
  return (
    <>
      <Flex gap={16} wrap>
        <Form.Item label="数据集名称" name="name" rules={required}>
          <Input maxLength={48} />
        </Form.Item>
        <Form.Item label="用途说明" name="description">
          <Input maxLength={200} style={{ width: 340 }} />
        </Form.Item>
      </Flex>
      <UniverseFields />
    </>
  );
}
/** 选中版本只作为新版本的初始值。 */
export function DatasetList({
  items,
  edit,
  show,
  refresh,
}: {
  items: Dataset[];
  show: (id: number) => void;
  refresh: () => void;
  edit: (item: Dataset) => void;
}) {
  const [current, set] = useState<Dataset>();
  const { message } = App.useApp();
  async function preview(id: number) {
    try {
      const r = await request<{ id: number }>(
        "quant/datasets/" + id + "/preview",
        "POST",
      );
      if (r) {
        refresh();
        show(r.id);
      }
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <>
      <Tabs
        items={[
          {
            key: "list",
            label: "数据集版本",
            children: (
              <Table
                size="small"
                rowKey="id"
                dataSource={items}
                pagination={{ pageSize: 5, hideOnSinglePage: true }}
                scroll={{ x: 1150 }}
                columns={[
                  {
                    title: "数据集版本",
                    render: (_, x) => x.name + " #" + x.id,
                  },
                  {
                    title: "股票池",
                    render: (_, x) =>
                      x.body.rules.include_bj ? "沪深京" : "沪深",
                  },
                  {
                    title: "样本限制",
                    render: (_, r) =>
                      [
                        poolLabel(r.body.pool),
                        r.body.pool?.age
                          ? "上市 " + r.body.pool.age + " 日"
                          : "",
                      ]
                        .filter(Boolean)
                        .join(" · ") || "不限",
                  },
                  {
                    title: "目标",
                    render: (_, r) =>
                      "T+" +
                      r.body.learning.horizon +
                      " " +
                      target(r.body.learning),
                  },
                  { title: "历史交易日", render: (_, x) => x.body.days },
                  {
                    title: "截止日",
                    render: (_, x) => x.body.end ?? "最新收盘日",
                  },
                  {
                    title: "特征数",
                    render: (_, x) => x.body.learning.features.length,
                  },
                  {
                    title: "分段",
                    render: (_, x) =>
                      x.body.learning.segments ? "固定" : "滚动",
                  },
                  {
                    title: "最近预览",
                    render: (_, x) =>
                      x.preview_id ? (
                        <Button type="link" onClick={() => show(x.preview_id!)}>
                          {x.preview_state === "done"
                            ? x.flagged + " 项提示"
                            : x.preview_state === "queued"
                              ? "排队"
                              : x.preview_state === "running"
                                ? "检查中"
                                : "未完成"}
                        </Button>
                      ) : (
                        "未检查"
                      ),
                  },
                  {
                    title: "操作",
                    fixed: "right",
                    width: 245,
                    render: (_, x) => (
                      <Space>
                        <Button onClick={() => preview(x.id)}>预览</Button>
                        <Button onClick={() => edit(x)}>编辑</Button>
                        <Button onClick={() => set(x)}>创建模型</Button>
                      </Space>
                    ),
                  },
                ]}
              />
            ),
          },
          {
            key: "coverage",
            label: "数据依赖与覆盖",
            children: <DatasetCoverage items={items} refresh={refresh} />,
          },
        ]}
      />
      <Drawer
        width="min(930px,96vw)"
        destroyOnHidden
        title="新建模型"
        open={!!current}
        onClose={() => set(undefined)}
      >
        {current && (
          <ModelEditor
            datasets={items}
            dataset={current}
            onSaved={(id) => {
              set(undefined);
              refresh();
              if (id) show(id);
            }}
          />
        )}
      </Drawer>
    </>
  );
}
