import { Empty, Flex, Select, Table, Tag, Button, Typography } from "antd";
import { useState } from "react";
import type { Run } from "./ModelList";
import { grade } from "./VersionRanking";
import { target } from "./targets";

const pct = (v?: number | null) =>
  v == null ? "—" : (v * 100).toFixed(2) + "%";
const series = (r: Run) => r.request.params.learning.series;

/** 只展示已产出模型的训练。版本号直接引用训练主键，报告与审核共用该编号。 */
export function ModelEvaluations({
  runs,
  loading,
  show,
}: {
  runs: Run[];
  loading: boolean;
  show: (id: number) => void;
}) {
  const [filter, setFilter] = useState<string>();
  const versions = runs.filter(
    (r) => r.state === "done" && r.model_id === r.id,
  );
  const rows = versions.filter((r) => !filter || series(r) === filter);
  return (
    <Flex vertical gap={12}>
      <Flex wrap align="center" gap={12}>
        <Select
          allowClear
          showSearch
          placeholder="全部模型"
          aria-label="按模型筛选评测"
          style={{ width: 240, maxWidth: "100%" }}
          value={filter}
          onChange={setFilter}
          options={[...new Set(versions.map(series))].map((value) => ({
            value,
            label: value,
          }))}
        />
        <Typography.Text type="secondary">
          共 {rows.length} 个版本 · 版本号与训练任务编号一致
        </Typography.Text>
      </Flex>
      <Table<Run>
        key={filter ?? ""}
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        scroll={{ x: 1240 }}
        locale={{
          emptyText: (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={
                versions.length
                  ? "没有匹配的模型版本"
                  : "暂无模型版本，请先在模型列表完成训练"
              }
            />
          ),
        }}
        columns={[
          {
            title: "模型版本",
            render: (_, r) => (
              <Button type="link" onClick={() => show(r.id)}>
                {series(r)} #{r.id}
              </Button>
            ),
          },
          {
            title: "算法",
            render: (_, r) => r.request.params.learning.algorithm,
          },
          { title: "预测目标", render: (_, r) => target(r.target ?? "—") },
          { title: "训练截止日", render: (_, r) => r.request.params.end },
          {
            title: "状态",
            render: (_, r) =>
              r.active ? (
                <Tag color="green">已启用</Tag>
              ) : r.passed ? (
                "可启用"
              ) : (
                "未通过"
              ),
          },
          {
            title: "得分 · 评级",
            align: "right",
            render: (_, r) => grade(r.preference),
          },
          {
            title: "Rank IC",
            align: "right",
            render: (_, r) => r.rank_ic?.toFixed(4) ?? "—",
          },
          {
            title: "前十胜率",
            align: "right",
            dataIndex: "top10",
            render: pct,
          },
          {
            title: "年化超额",
            align: "right",
            dataIndex: "annual_excess",
            render: pct,
          },
          {
            title: "最大回撤",
            align: "right",
            dataIndex: "drawdown",
            render: pct,
          },
          {
            title: "报告",
            render: (_, r) =>
              r.evaluation_id ? (
                <Button onClick={() => show(r.id)}>评测详情</Button>
              ) : (
                <Typography.Text type="secondary">
                  仅有摘要，重新训练可生成完整评测
                </Typography.Text>
              ),
          },
        ]}
      />
    </Flex>
  );
}
