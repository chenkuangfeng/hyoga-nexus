import { Alert, App, Button, Space, Table } from "antd";
import { useMutation } from "@tanstack/react-query";
import { request } from "../../api";
import { series, target, type Model } from "./Signals";
/** 版本与训练任务共享编号，审核操作完成后重新读取所有系列的启用状态。 */
export function ModelList({
  models,
  show,
  refresh,
}: {
  models: Model[];
  show: (id: number) => void;
  refresh: () => void;
}) {
  const { message } = App.useApp();
  const release = useMutation({
    mutationFn: (x: Model) =>
      request("quant/models/" + x.id + "/release?enabled=" + !x.active, "POST"),
    onSuccess: () => {
      refresh();
      message.success("模型状态已更新");
    },
    onError: (e) => message.error(e.message),
  });
  return (
    <>
      <Alert message="同系列仅启用一个版本。更换父模型会停用其个股模型。其他系列独立运行。" />
      <Table<Model>
        rowKey="id"
        size="small"
        scroll={{ x: 880 }}
        dataSource={models}
        columns={[
          { title: "版本", render: (_, x) => "#" + x.id },
          {
            title: "系列 / 证券",
            render: (_, x) => series(x.scope),
          },
          {
            title: "学习器",
            render: (_, x) => x.learning?.algorithm ?? "LightGBM",
          },
          {
            title: "周期",
            render: (_, x) => "T+" + (x.learning?.horizon ?? 5),
          },
          {
            title: "标签",
            render: (_, x) => target(x.learning?.target ?? "excess"),
          },
          {
            title: "特征数",
            render: (_, x) => x.learning?.features.length ?? 20,
          },
          { title: "训练数据截至", dataIndex: "through" },
          {
            title: "状态",
            render: (_, x) => (x.active ? "已启用" : "未启用"),
          },
          {
            title: "操作",
            render: (_, x) => (
              <Space>
                <Button onClick={() => show(x.id)}>评估</Button>
                <Button
                  disabled={release.isPending}
                  onClick={() => release.mutate(x)}
                >
                  {x.active ? "停用" : "审核启用"}
                </Button>
              </Space>
            ),
          },
        ]}
      />
    </>
  );
}
