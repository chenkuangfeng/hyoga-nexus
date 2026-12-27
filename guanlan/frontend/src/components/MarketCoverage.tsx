import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Space, Tag, Typography } from "antd";
import { request } from "../api";

interface Coverage {
  database: string;
  bars: string;
  end: string;
  markets: {
    market: string;
    day?: string;
    known: boolean;
    total: number;
    expected: number;
    received: number;
  }[];
}

/** 仅查询本地最近交易日的实际覆盖，手动刷新不派发采集。 */
export function MarketCoverage() {
  const { data, refetch, isFetching, isError } = useQuery({
    queryKey: ["market-coverage"],
    queryFn: () => request<Coverage>("market-coverage"),
    staleTime: 60000,
  });
  return (
    <Card
      size="small"
      style={{ marginBottom: 16 }}
      title="全市场日线覆盖"
      extra={
        <Button type="link" loading={isFetching} onClick={() => refetch()}>
          检查数据
        </Button>
      }
    >
      {isError && (
        <Alert type="warning" message="无法读取日线覆盖，请重新检查" />
      )}
      {data && (
        <Space direction="vertical">
          <Space wrap>
            {data.markets.map((m) => (
              <Tag
                key={m.market}
                color={
                  m.known && m.expected && m.received === m.expected
                    ? "success"
                    : "warning"
                }
              >
                {m.market} · {m.total} 只 · {m.day ?? "暂无交易日"} ·{" "}
                {m.day && m.expected
                  ? `${m.received}/${m.expected}（${((100 * m.received) / m.expected).toFixed(1)}%）`
                  : "暂无覆盖率"}
                {m.day && m.expected > m.received && " · 缺 " + (m.expected - m.received) + " 只"}
                {!m.known && " · 截止日日历缺失"}
              </Tag>
            ))}
          </Space>
          <Typography.Text type="secondary">
            截至 {data.end}，按最近已知开市日统计，排除已知停牌。日线含索引{" "}
            {data.bars}，数据库共 {data.database}。
          </Typography.Text>
        </Space>
      )}
    </Card>
  );
}
