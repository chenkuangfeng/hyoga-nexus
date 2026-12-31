import {drill} from "../features/overview/context";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Card,
  Col,
  Flex,
  Input,
  Row,
  Select,
  Spin,
  Statistic,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { request } from "../api";

type Entry = {
  security_id: string;
  industry: string | null;
  change_pct: number | null;
  streak: number | null;
  prev_streak: number | null;
  break_count: number | null;
  amount: number | null;
  provider: string;
};
type Member = {
  symbol: string;
  status: string;
  reason: string | null;
  change_pct: number | null;
  source: string;
  provider: string | null;
  evidence: string | null;
};
type Group = {
  level: number;
  members: Member[];
  valid: number;
  advanced: number;
  broken: number;
  excluded: number;
  rate: number | null;
  samples: number;
  average: number | null;
  median: number | null;
  positive: number | null;
};
type Snapshot = {
  progress: {
    previous: string | null;
    groups: Group[];
    gap: string | null;
  } | null;
  version: string;
  breadth: {
    up: number | null;
    flat: number | null;
    down: number | null;
    valid: number | null;
    total: number | null;
    up_ratio: number | null;
    amount: number | null;
    provider: string;
    gap: string | null;
  } | null;
  boards: {
    pools: Record<string, Entry[]>;
    ladder: { level: number; count: number }[];
    unclassified: number;
    touched: number | null;
    seal_ratio: number | null;
    break_ratio: number | null;
    gap: string | null;
  } | null;
};

const percent = (v: number | null) =>
  v == null ? "—" : (v * 100).toFixed(2) + "%";
const amount = (v: number | null) => (v == null ? "—" : (v / 1e8).toFixed(2));
const markets = ["沪市", "深市", "北交所", "港股"].map((label, i) => ({
  label,
  value: ["SH", "SZ", "BJ", "HK"][i],
}));

/** 日期和市场共同决定缓存范围，切换时不沿用上一份快照。 */
export function SentimentPage({ active }: { active: boolean }) {
  const today = new Date().toLocaleDateString("sv-SE", {
    timeZone: "Asia/Shanghai",
  });
  const [day, setDay] = useState(drill("/sentiment")?.day??today);
  const [market, setMarket] = useState<string>(drill("/sentiment")?.market??"SH");
  const query = useQuery({
    queryKey: ["sentiment", "lightweight", "2", market, day],
    queryFn: () => request<Snapshot>(`sentiment/${day}?market=${market}`),
    enabled: active && !!day && day <= today,
  });
  const b = query.data?.breadth;
  const boards = query.data?.boards;
  return (
    <Flex vertical gap="middle">
      <Flex wrap gap="small" align="center">
        <Typography.Title level={4} style={{ margin: 0 }}>
          市场情绪
        </Typography.Title>
        <Tag>轻量 · 本地数据 v{query.data?.version ?? "2"}</Tag>
        <Select
          aria-label="交易所"
          options={markets}
          value={market}
          onChange={setMarket}
          style={{ width: 110 }}
        />
        <Input
          aria-label="统计日期"
          type="date"
          max={today}
          value={day}
          onChange={(e) => setDay(e.target.value)}
          style={{ width: 170 }}
        />
        <Button
          disabled={!day || day > today}
          loading={query.isFetching}
          onClick={() => query.refetch()}
        >
          刷新
        </Button>
      </Flex>
      {(!day || day > today) && (
        <Alert message="请选择今天或更早的日期" type="info" />
      )}
      {query.isLoading && <Spin />}
      {query.isError && (
        <Alert
          type="error"
          message="市场情绪读取失败"
          description={query.error.message}
        />
      )}
      {query.data && (
        <>
          <Card title="市场广度" extra={b && <Tag>{b.provider}</Tag>}>
            {b ? (
              <>
                <Row gutter={[16, 16]}>
                  {Object.entries({
                    上涨: b.up,
                    平盘: b.flat,
                    下跌: b.down,
                    上涨占比: percent(b.up_ratio),
                    "有效 / 预期": `${b.valid ?? "—"} / ${b.total ?? "—"}`,
                    [market === "HK" ? "成交额（亿港元）" : "成交额（亿元）"]:
                      amount(b.amount),
                  }).map(([title, value]) => (
                    <Col key={title} xs={12} md={8} xl={4}>
                      <Statistic title={title} value={value ?? "—"} />
                    </Col>
                  ))}
                </Row>
                {b.gap && <Alert type="warning" message={b.gap} />}
              </>
            ) : (
              "当日无可见市场汇总，请检查实时与盘中计划或切换交易日。"
            )}
          </Card>
          {query.data.progress && (
            <PromotionCard progress={query.data.progress} key={market + day} />
          )}
          {boards ? (
            <Card title="涨停与炸板">
              <Row gutter={16}>
                <Col span={8}>
                  <Statistic title="触板家数" value={boards.touched ?? "—"} />
                </Col>
                <Col span={8}>
                  <Statistic
                    title="封板率"
                    value={percent(boards.seal_ratio)}
                  />
                </Col>
                <Col span={8}>
                  <Statistic
                    title="炸板率"
                    value={percent(boards.break_ratio)}
                  />
                </Col>
              </Row>
              {boards.gap && <Alert type="warning" message={boards.gap} />}
              <Flex wrap gap="small" style={{ marginTop: 16 }}>
                连板天梯
                {boards.ladder.map((item) => (
                  <Tag color="blue" key={item.level}>
                    {item.level} 板 · {item.count} 家
                  </Tag>
                ))}
                {!!boards.unclassified && (
                  <Tag>板数未知 · {boards.unclassified} 家</Tag>
                )}
                {!boards.pools["涨停"].length && "暂无记录"}
              </Flex>
              <Tabs
                key={market + day}
                items={Object.entries(boards.pools).map(([name, rows]) => ({
                  key: name,
                  label: name + " " + (rows.length || "—"),
                  children: (
                    <Table<Entry>
                      rowKey="security_id"
                      size="small"
                      scroll={{ x: 760 }}
                      dataSource={rows}
                      pagination={{ pageSize: 10, showSizeChanger: false }}
                      locale={{
                        emptyText:
                          "当日无可见记录，请检查资金与榜单计划或切换交易日。",
                      }}
                      columns={[
                        { title: "证券", dataIndex: "security_id" },
                        { title: "行业", dataIndex: "industry" },
                        {
                          title: "涨跌幅",
                          dataIndex: "change_pct",
                          render: percent,
                        },
                        {
                          title: "成交额（亿元）",
                          dataIndex: "amount",
                          render: amount,
                        },
                        { title: "连板", dataIndex: "streak" },
                        { title: "昨日连板", dataIndex: "prev_streak" },
                        { title: "炸板次数", dataIndex: "break_count" },
                        { title: "来源", dataIndex: "provider" },
                      ]}
                    />
                  ),
                }))}
              />
              <Typography.Text type="secondary">
                仅统计已收录的榜单证券。封板率与炸板率均以涨停和炸板两池去重后的触板家数为分母。
              </Typography.Text>
            </Card>
          ) : (
            <Alert type="info" message="港股不适用涨跌停池与连板统计" />
          )}
        </>
      )}
    </Flex>
  );
}

/** 展开到逐股证据，区分晋级分母与涨跌幅样本。 */
function PromotionCard({
  progress,
}: {
  progress: NonNullable<Snapshot["progress"]>;
}) {
  return (
    <Card
      title="昨日涨停股表现"
      extra={progress.previous && <Tag>前交易日 {progress.previous}</Tag>}
    >
      {progress.gap ? (
        <Alert type="info" message={progress.gap} />
      ) : (
        <>
          <Table<Group>
            size="small"
            rowKey="level"
            dataSource={progress.groups}
            pagination={false}
            scroll={{ x: 980 }}
            expandable={{
              expandedRowRender: (group) => (
                <Table<Member>
                  rowKey="symbol"
                  size="small"
                  dataSource={group.members}
                  pagination={{ pageSize: 10, showSizeChanger: false }}
                  columns={[
                    { title: "证券", dataIndex: "symbol" },
                    { title: "昨日来源", dataIndex: "source" },
                    { title: "判定", dataIndex: "status" },
                    {
                      title: "当日涨跌幅",
                      dataIndex: "change_pct",
                      render: percent,
                    },
                    {
                      title: "依据",
                      render: (_, m) =>
                        m.reason ?? [m.evidence, m.provider].join(" · "),
                    },
                  ]}
                />
              ),
            }}
            columns={[
              {
                title: "梯队",
                dataIndex: "level",
                render: (n: number) => (n ? n + " 进 " + (n + 1) : "未知"),
              },
              { title: "昨日", render: (_, g) => g.members.length },
              {
                title: "晋级 / 有效",
                render: (_, g) => g.advanced + " / " + g.valid,
              },
              { title: "晋级率", dataIndex: "rate", render: percent },
              { title: "断板", dataIndex: "broken" },
              { title: "排除", dataIndex: "excluded" },
              { title: "收益样本", dataIndex: "samples" },
              { title: "平均涨跌", dataIndex: "average", render: percent },
              { title: "涨跌中位数", dataIndex: "median", render: percent },
              { title: "正收益率", dataIndex: "positive", render: percent },
            ]}
          />
          <Typography.Text type="secondary">
            按前交易日涨停池固定分组。晋级率只统计可判定证券，收益另需有效涨跌幅。展开梯队查看判定依据和排除原因。
          </Typography.Text>
        </>
      )}
    </Card>
  );
}
