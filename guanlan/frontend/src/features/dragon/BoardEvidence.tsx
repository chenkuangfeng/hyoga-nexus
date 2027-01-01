import { useState } from "react";
import { BoardMembers } from "./BoardMembers";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Table, Typography } from "antd";
import { request } from "../../api";

type Board = {
  kind: string;
  leader: string | null;
  name: string;
  code: string | null;
  quote_code: string | null;
  change_pct: number | null;
  gain_rank: string | null;
  inflow_yi: number | null;
  outflow_yi: number | null;
  flow_net_yi: number | null;
  flow_leader: string | null;
  net_yi: number | null;
  amount_yi: number | null;
  rising: number | null;
  falling: number | null;
};

const value = (n: number | string | null) => n ?? "—";

/** 只查看披露日采集的同花顺原值。未建立映射的概念也保留名称。 */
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
      extra={<Typography.Text type="secondary">{day} 观测</Typography.Text>}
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
          暂无披露日观测。可在资金流向与市场情绪计划采集同花顺个股行业、个股概念及对应快照。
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
                    title={"查看" + r.name + "同日成员"}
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
              {
                title: "涨幅（%）",
                align: "right",
                dataIndex: "change_pct",
                render: value,
              },
              {
                title: "涨幅排名",
                align: "right",
                dataIndex: "gain_rank",
                render: value,
              },
              {
                title: "详情净流入（亿）",
                align: "right",
                dataIndex: "net_yi",
                render: value,
              },
              {
                title: "成交额（亿）",
                align: "right",
                dataIndex: "amount_yi",
                render: value,
              },
              {
                title: "涨 / 跌家数",
                align: "right",
                render: (_, r) => value(r.rising) + " / " + value(r.falling),
              },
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
              { title: "行业页领涨股", dataIndex: "leader", render: value },
            ]}
          />
          <Typography.Text type="secondary">
            点击行业或概念查看同日成员。按披露日保存网页快照，来源未标明资金交易日。即时资金榜仅覆盖首页
            50 行，净额与详情净流入分别取自原页面。缺失值显示为“—”。
          </Typography.Text>
        </>
      )}
    </Card>
  );
}
