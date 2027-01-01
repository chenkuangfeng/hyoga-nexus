import { useState } from "react";
import { BoardMembers } from "./BoardMembers";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Table, Typography } from "antd";
import { request } from "../../api";

type Board = {
  kind: string;
  name: string;
  code: string | null;
  quote_code: string | null;
  member_day: string;
  opening: number | null;
  high: number | null;
  low: number | null;
  closing: number | null;
  volume: number | null;
  amount: number | null;
  inflow_yi: number | null;
  outflow_yi: number | null;
  flow_net_yi: number | null;
  flow_leader: string | null;
};

const value = (n: number | string | null) => n ?? "—";

/** 使用截至披露日的归属与当日日线。未建立映射的概念也保留名称。 */
export function BoardEvidence({
  symbol,
  day,
}: {
  symbol: string;
  day: string;
}) {
  const [selected, select] = useState<{
    board: Board;
    day: string;
    symbol: string;
  }>();
  const supported = /^(SH|SZ|BJ)\./.test(symbol);
  const query = useQuery({
    queryKey: ["dragon", "boards", symbol, day],
    enabled: supported,
    queryFn: () =>
      request<Board[]>("dragon/boards?" + new URLSearchParams({ symbol, day })),
  });
  if (!supported) return null;
  return (
    <Card
      size="small"
      title="同花顺板块"
      extra={<Typography.Text type="secondary">{day} 披露</Typography.Text>}
      loading={query.isLoading}
    >
      {query.isError ? (
        <Alert
          type="error"
          message="板块数据读取失败"
          action={<Button onClick={() => query.refetch()}>重试</Button>}
        />
      ) : !query.data?.length ? (
        <Typography.Text type="secondary">
          暂无成员记录。请在基础数据中采集行业成员和概念成员，在收盘行情中采集板块日线。
        </Typography.Text>
      ) : (
        <>
          {selected?.day === day && selected.symbol === symbol && (
            <BoardMembers
              board={selected.board}
              day={day}
              close={() => select(undefined)}
            />
          )}
          <Table<Board>
            key={day + symbol}
            rowKey={(r) => r.kind + r.name}
            size="small"
            scroll={{ x: 1430 }}
            pagination={{
              pageSize: 6,
              hideOnSinglePage: true,
              showSizeChanger: false,
            }}
            dataSource={query.data}
            columns={[
              {
                title: "行业 / 概念",
                render: (_, r) => (
                  <Button
                    size="small"
                    type="link"
                    title={"查看" + r.name + "成员"}
                    onClick={() => select({ board: r, day, symbol })}
                  >
                    {r.kind} · {r.name}
                  </Button>
                ),
                dataIndex: "name",
                fixed: "left",
                width: 200,
                ellipsis: true,
              },
              {
                title: "指数代码",
                align: "right",
                render: (_, r) => (r.code ? value(r.quote_code) : "未匹配"),
              },
              { title: "成员观测日", dataIndex: "member_day" },
              { title: "开盘", dataIndex: "opening", render: value },
              { title: "最高", dataIndex: "high", render: value },
              { title: "最低", dataIndex: "low", render: value },
              { title: "收盘", dataIndex: "closing", render: value },
              { title: "成交量", dataIndex: "volume", render: value },
              { title: "成交额", dataIndex: "amount", render: value },
              {
                title: "资金榜流入 / 流出（亿）",
                align: "right",
                render: (_, r) =>
                  value(r.inflow_yi) + " / " + value(r.outflow_yi),
              },
              {
                title: "资金榜净额（亿）",
                align: "right",
                dataIndex: "flow_net_yi",
                render: value,
              },
              {
                title: "资金榜领涨股",
                dataIndex: "flow_leader",
                render: value,
              },
            ]}
          />
          <Typography.Text type="secondary">
            点击行业或概念查看截至披露日的成员。行情取披露日日线。资金榜仅覆盖观测日首页 50 行，来源未标明资金交易日。
          </Typography.Text>
        </>
      )}
    </Card>
  );
}
