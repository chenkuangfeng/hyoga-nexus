import { useState } from "react";
import { Card, Drawer, Empty, Flex, Segmented, Typography, Button } from "antd";
import { Bars, sums } from "../shared/Charts";
import { usePanel } from "./data";

/** 席位标签、基金份额和股东公告分别展示，避免代理指标混同实际交易。 */
export function Activity({
  market,
  day,
  active,
}: {
  market: string;
  day: string;
  active: boolean;
}) {
  const [window, setWindow] = useState(5),
    [detail, setDetail] = useState<string[]>();
  const seats = usePanel("seats", market, day, window, active);
  const index = usePanel("index", market, day, window, active);
  const holders = usePanel("holders", market, day, window, active);
  const bars = index.data?.indexes ?? [],
    funds = index.data?.funds ?? [];
  const records = holders.data?.holders ?? [];
  return (
    <>
      <Flex align="center" gap={16}>
        <Typography.Title level={4} style={{ margin: 0 }}>
          市场参与动向
        </Typography.Title>
        <Segmented
          value={window}
          onChange={setWindow}
          options={[1, 5, 20].map((value) => ({ value, label: value + " 日" }))}
        />
      </Flex>
      <div className="gl-dash">
        {["量化", "游资"].map((name) => {
          const rows = (seats.data?.seats ?? []).filter((r) =>
            name === "量化"
              ? r.label?.includes("量化")
              : r.code && !r.label?.includes("量化"),
          );
          return (
            <Card
              key={name}
              loading={seats.isLoading}
              title={name + "动向 · 净额（万元）"}
              extra={<a href="#/hot-money/profiles">游资看板</a>}
            >
              <Bars
                signed
                points={sums(
                  rows,
                  (r) => r.name,
                  (r) => r.net / 1e4,
                )
                  .sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
                  .slice(0, 6)}
                onPick={(p) =>
                  setDetail(
                    rows
                      .filter((r) => r.name === p.label)
                      .map(
                        (r) =>
                          r.day +
                          "　" +
                          r.symbol +
                          "　" +
                          (r.net / 1e4).toFixed(1) +
                          " 万　" +
                          (r.label ?? "未标注") +
                          "　" +
                          (r.evidence ?? ""),
                      ),
                  )
                }
              />
              <Typography.Text type="secondary">
                {seats.data?.start} — {seats.data?.day} ·{" "}
                {name === "量化"
                  ? "仅人工标注的量化席位"
                  : "其他可识别营业部，非账户身份认定"}
              </Typography.Text>
            </Card>
          );
        })}
        <Card
          loading={index.isLoading}
          title="宽基动向 · 指数涨跌"
          extra={
            <Button
              onClick={() =>
                setDetail(
                  funds.map(
                    (x) =>
                      x.stamp +
                      "　" +
                      x.fund_name +
                      "　" +
                      x.shares +
                      " 份" +
                      (x.delta == null
                        ? ""
                        : " · 较 " + x.since + " 变化 " + x.delta + " 份"),
                  ),
                )
              }
            >
              ETF 份额
            </Button>
          }
        >
          <Bars
            signed
            unit="%"
            points={bars
              .filter(
                (r) =>
                  r.stamp === index.data?.day &&
                  r.prev_close > 0 &&
                  r.close != null,
              )
              .map((r) => ({
                label: r.name || r.index_id,
                value: 100 * (r.close / r.prev_close - 1),
              }))}
            onPick={(p) =>
              setDetail(
                bars
                  .filter((r) => (r.name || r.index_id) === p.label)
                  .map(
                    (r) =>
                      r.stamp + "　收盘 " + r.close + "　成交额 " + r.amount,
                  ),
              )
            }
          />
        </Card>
        <Card
          title="国家队 · 公开持仓"
          loading={holders.isLoading}
          extra="按披露期"
        >
          {!records.length ? (
            <Empty description="暂无可核验公告日期的持仓" />
          ) : (
            records
              .slice(-6)
              .reverse()
              .map((r, i) => (
                <p key={i}>
                  {r.holder}　{r.security_id}　{r.shares} 股　变动{" "}
                  {r.change ?? "—"}　报告期 {r.report_period} · 公告{" "}
                  {r.announced}
                </p>
              ))
          )}
          <Typography.Text type="secondary">
            不以 ETF 异动推断特定主体当日交易
          </Typography.Text>
        </Card>
      </div>
      <Drawer
        open={!!detail}
        title="观察明细"
        onClose={() => setDetail(undefined)}
      >
        {detail?.length ? detail.map((r, i) => <p key={i}>{r}</p>) : <Empty />}
      </Drawer>
    </>
  );
}
