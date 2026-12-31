import { Alert, Flex, Table, Typography } from "antd";
const pct = (v?: number | null) =>
  v == null ? "—" : (v * 100).toFixed(2) + "%";
type Sample = { day: string; actual: number; base: number; total: number };
export type PersonalResult = {
  count: number;
  test_count: number;
  start: string;
  passed: boolean;
  base: number;
  constant: number;
  error: number;
  history: Sample[];
};
/** 比较两种预测和历史均值。 */
export function PersonalReport({ data }: { data: PersonalResult }) {
  const benchmark = "个股历史均值";
  return (
    <Flex vertical gap={12}>
      <Alert
        type={data.passed ? "success" : "warning"}
        message={
          data.passed
            ? "通过个股实验，可在模型中心审核"
            : "未稳定优于通用预测及" + benchmark
        }
        description={
          "历史样本 " +
          data.count +
          " · 自 " +
          data.start +
          " 起验证 " +
          data.test_count +
          " 个非重叠窗口"
        }
      />
      <Typography.Text>
        平均绝对误差 · 通用 {pct(data.base)} / {benchmark} {pct(data.constant)}{" "}
        / 个股预测 {pct(data.error)}
      </Typography.Text>
      <Table
        rowKey="day"
        size="small"
        pagination={{ pageSize: 5 }}
        dataSource={data.history}
        columns={[
          { title: "信号日", dataIndex: "day" },
          { title: "通用预测", render: (_, x) => pct(x.base) },
          { title: "修正后", render: (_, x) => pct(x.total) },
          { title: "实际超额", render: (_, x) => pct(x.actual) },
        ]}
      />
    </Flex>
  );
}
