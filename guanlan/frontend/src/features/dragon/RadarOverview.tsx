import { Card, Flex, Button, Typography, Tag } from "antd";
import { Bars } from "../shared/Charts";
import { label, money, net, type Radar, type Listing } from "./radar";

/** 截面与历史趋势分别使用当日股票和逐日去重记录。 */
export function RadarOverview({
  data,
  rows,
  select,
  date,
}: {
  data: Radar;
  rows: Listing[];
  select: (r: Listing) => void;
  date: (v: string) => void;
}) {
  const days = [...new Set(data.rows.map((r) => r.day))].sort().slice(-5);
  const industries = new Map<string, number>(),
    seats = new Map<string, { name: string; value: number }>();
  for (const r of rows) {
    if (r.industry)
      industries.set(r.industry, (industries.get(r.industry) ?? 0) + 1);
    for (const s of r.seats)
      if (s.code && s.net != null && s.window === "单日")
        seats.set(s.code, {
          name: s.alias || s.name,
          value: (seats.get(s.code)?.value ?? 0) + s.net,
        });
  }
  const alerts = rows.filter((r) => r.watch || r.follow);
  return (
    <>
      <div className="dragon-metrics">
        {[
          ["上榜股票", rows.length],
          ["单日净额", money(net(rows))],
          ["净买入", rows.filter((r) => (r.net ?? 0) > 0).length],
          ["净卖出", rows.filter((r) => (r.net ?? 0) < 0).length],
          ["重复上榜", rows.filter((r) => r.hits > 1).length],
          ["关注命中", alerts.length],
        ].map(([title, value]) => (
          <Card key={title} size="small">
            <Typography.Text type="secondary">{title}</Typography.Text>
            <strong>{value}</strong>
          </Card>
        ))}
      </div>
      <div className="dragon-ranks">
        <Card size="small" title="近五个披露日 · 单日净额">
          <Bars
            signed
            unit="万"
            points={days.flatMap((d) => {
              const n = net(data.rows.filter((r) => r.day === d));
              return n == null
                ? []
                : [{ label: d.slice(5), value: n / 1e4, link: d }];
            })}
            onPick={(p) => date(p.link!)}
          />
        </Card>
        <Card size="small" title="上榜行业">
          <Bars
            points={[...industries]
              .sort((a, b) => b[1] - a[1])
              .slice(0, 5)
              .map(([label, value]) => ({ label, value }))}
            unit="只"
          />
        </Card>
        <Card size="small" title="有代码席位 · 净额前五">
          <Bars
            signed
            unit="万"
            points={[...seats]
              .sort((a, b) => b[1].value - a[1].value)
              .slice(0, 5)
              .map(([link, s]) => ({
                label: s.name,
                link,
                value: s.value / 1e4,
              }))}
          />
        </Card>
      </div>
      <Card
        size="small"
        title="当日量化精选"
        extra={<a href="#/dragon/picks">查看报告与日期回放 →</a>}
      >
        <Flex wrap gap={8}>
          {data.picks.length ? (
            data.picks.map((p) => (
              <Tag key={p.symbol}>
                {p.name ||
                  rows.find((r) => r.symbol === p.symbol)?.name ||
                  "名称缺失"}{" "}
                {p.symbol} · {p.score ?? "—"} 分 · {p.edition}
              </Tag>
            ))
          ) : (
            <Typography.Text type="secondary">
              该日暂无已发布名单，可在量化精选中手动回放。
            </Typography.Text>
          )}
        </Flex>
        {alerts.length > 0 && (
          <Flex wrap align="center">
            自选或关注席位命中{" "}
            {alerts.map((r) => (
              <Button type="link" key={r.symbol} onClick={() => select(r)}>
                {label(r)}
              </Button>
            ))}
          </Flex>
        )}
      </Card>
    </>
  );
}
