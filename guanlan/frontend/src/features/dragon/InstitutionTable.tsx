import { Alert, Button, Flex, Progress, Table } from "antd";
import type { InstitutionStock } from "../overview/data";

/** 匿名机构只能按股票比较披露频率，搜索保留原窗口排名。 */
export function InstitutionTable({
  rows,
  days,
  search,
  loading,
  refresh,
}: {
  rows: InstitutionStock[];
  days: number;
  search: string;
  loading: boolean;
  refresh: () => void;
}) {
  const ranked = rows
    .map((row, i) => ({ ...row, rank: i + 1 }))
    .filter((r) => [r.name, r.symbol].join(" ").includes(search.trim()));
  return (
    <Flex vertical gap={12}>
      <Alert
        showIcon
        type="info"
        message="机构专用未披露具体机构。按股票参与天数排名，同日多次上榜只算一天，买卖榜可重叠。"
      />
      <Flex justify="space-between" align="center">
        <strong>机构参与股票 · {ranked.length} 只</strong>
        <Button loading={loading} onClick={refresh}>
          刷新
        </Button>
      </Flex>
      <Table
        size="small"
        loading={loading}
        rowKey="symbol"
        dataSource={ranked}
        pagination={{ defaultPageSize: 10, hideOnSinglePage: true }}
        scroll={{ x: 800 }}
        locale={{ emptyText: "当前窗口暂无匹配的机构专用披露" }}
        columns={[
          { title: "类型", width: 70, render: () => "机构" },
          { title: "活跃排名", dataIndex: "rank", width: 86 },
          {
            title: "股票",
            render: (_, r) => (
              <a href={"#/market/" + r.symbol}>
                {r.name || "名称缺失"} {r.symbol}
              </a>
            ),
          },
          {
            title: "活跃日占比",
            width: 170,
            render: (_, r) =>
              days ? (
                <Progress
                  size="small"
                  percent={Math.round((100 * r.active) / days)}
                  format={() => r.active + " / " + days + " 天"}
                />
              ) : (
                "—"
              ),
          },
          {
            title: "买榜天数",
            dataIndex: "buy_days",
            align: "right",
            sorter: (a, b) => a.buy_days - b.buy_days,
          },
          {
            title: "卖榜天数",
            dataIndex: "sell_days",
            align: "right",
            sorter: (a, b) => a.sell_days - b.sell_days,
          },
          {
            title: "最近参与",
            dataIndex: "day",
            align: "right",
            sorter: (a, b) => a.day.localeCompare(b.day),
          },
        ]}
      />
    </Flex>
  );
}
