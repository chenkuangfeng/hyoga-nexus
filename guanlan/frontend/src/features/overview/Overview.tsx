import { PageFrame } from "../shared/PageFrame";
import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Drawer,
  Empty,
  Flex,
  Input,
  Segmented,
  Statistic,
  Tag,
} from "antd";
import { Bars, sums } from "../shared/Charts";
import { usePanel } from "./data";
import { Activity } from "./Activity";

/** 总览日期与市场显式传入每个卡片，历史板块只查同日成员。 */
export function Overview({ active }: { active: boolean }) {
  const [market, setMarket] = useState("SH"),
    [date, setDate] = useState(""),
    [drawer, setDrawer] = useState<{
      title: string;
      rows?: string[];
      board?: string;
    }>();
  const marketData = usePanel("market", market, date, 20, active);
  const flows = usePanel("capital", market, date, 1, active);
  const members = usePanel(
    "members",
    market,
    date,
    1,
    !!drawer?.board,
    drawer?.board,
  );
  const d = marketData.data;
  const summary = d?.breadth?.filter((r) => r.stamp === d.day).at(-1);
  const boards = (d?.boards ?? [])
    .filter((r) => r.change_pct != null)
    .sort((a, b) => b.amount - a.amount)
    .slice(0, 12);
  const capital = (flows.data?.flows ?? []).filter((x) => x.net != null);
  const hot = (d?.hot ?? []).filter((r) => r.pool === "涨停");
  const metrics = {
    上涨: summary?.up,
    下跌: summary?.down,
    涨停: summary?.limit_up,
    跌停: summary?.limit_down,
    "成交额（亿元）":
      summary?.amount != null ? (summary.amount / 1e8).toFixed(2) : null,
  };
  const detail = (path: string, day = d?.day) => {
    sessionStorage.setItem(
      "gl.overview" + path,
      JSON.stringify({ market, day }),
    );
    location.hash = path;
  };
  return (
    <PageFrame title="市场总览" filters={<>
          <Segmented
            value={market}
            onChange={setMarket}
            options={["SH", "SZ", "BJ"].map((value, i) => ({
              value,
              label: ["沪市", "深市", "北交所"][i],
            }))}
          />
          <Input
            aria-label="总览日期"
            type="date"
            value={date || d?.day || ""}
            style={{ width: 168 }}
            onChange={(e) => setDate(e.target.value)}
          />
          <Button onClick={() => setDate("")}>最近交易日</Button>
          <Tag>{summary?.universe_id ?? "暂无同日汇总"}</Tag>
    </>}>
      <Flex vertical gap={16}>
        <div className="gl-stats">
          {Object.entries(metrics).map(([title, value]) => (
            <Statistic key={title} title={title} value={value ?? "—"} />
          ))}
        </div>
        {marketData.error && (
          <Alert
            type="warning"
            message={marketData.error.message}
            action={<Button onClick={() => marketData.refetch()}>重试</Button>}
          />
        )}
      <div className="gl-dash">
        <Card
          title="市场情绪 · 涨跌家数差"
          loading={marketData.isLoading}
          extra={
            <Button type="link" onClick={() => detail("/sentiment")}>
              情绪详情
            </Button>
          }
        >
          <Bars
            signed
            points={(d?.breadth ?? [])
              .filter(
                (r) =>
                  r.up != null &&
                  r.down != null &&
                  r.universe_id ===
                    (summary ?? d?.breadth?.at(-1))?.universe_id,
              )
              .slice(-8)
              .map((r) => ({ label: r.stamp, value: r.up - r.down }))}
            onPick={(p) => detail("/sentiment", p.label)}
          />
        </Card>
        <Card title="行业热度" extra="按成交额排列">
          {boards.length ? (
            <div className="gl-tiles">
              {boards.map((b) => (
                <button
                  key={b.subject}
                  style={{
                    flex:
                      Math.max(0.3, b.amount / (boards[0].amount || 1)) +
                      " 1 22%",
                    background: b.change_pct < 0 ? "#15978030" : "#db625730",
                  }}
                  onClick={() =>
                    setDrawer({ title: b.subject, board: b.subject })
                  }
                >
                  {b.subject}
                  <br />
                  {b.change_pct > 0 ? "+" : ""}
                  {b.change_pct}%
                </button>
              ))}
            </div>
          ) : (
            <Empty description="缺少当日行业行情" />
          )}
        </Card>
        <Card
          title="资金流向 · 本地样本"
          loading={flows.isLoading}
          extra={
            flows.error ? (
              <Button onClick={() => flows.refetch()}>重试</Button>
            ) : (
              "亿元"
            )
          }
        >
          <Bars
            signed
            points={sums(
              capital,
              (r) => r.bucket,
              (r) => r.net / 1e8,
            )}
            onPick={(p) =>
              setDrawer({
                title: p.label + "净额",
                rows: capital
                  .filter((r) => r.bucket === p.label)
                  .sort((a, b) => b.net - a.net)
                  .map(
                    (r) =>
                      r.security_id + "　" + (r.net / 1e4).toFixed(1) + " 万元",
                  ),
              })
            }
          />
        </Card>
        <Card
          title="盘后复盘 · 涨停分布"
          extra={
            <Button type="link" onClick={() => detail("/reviews")}>
              完整复盘
            </Button>
          }
        >
          <Bars
            points={sums(
              hot,
              (r) => r.industry || "未分类",
              () => 1,
            ).slice(0, 8)}
            unit=" 只"
            onPick={(p) =>
              setDrawer({
                title: p.label,
                rows: hot
                  .filter((r) => (r.industry || "未分类") === p.label)
                  .map(
                    (r) => r.security_id + "　" + (r.reason ?? "无题材说明"),
                  ),
              })
            }
          />
        </Card>
      </div>
      <Activity market={market} day={date} active={active} />
      <Drawer
        open={!!drawer}
        title={drawer?.title}
        onClose={() => setDrawer(undefined)}
      >
        {drawer?.board && members.data?.member_coverage === "partial" && (
          <Alert
            type="info"
            message="仅列出同日已观测的个股，未覆盖完整行业。"
          />
        )}
        {drawer?.board && members.data?.member_coverage === "conflict" && (
          <Alert
            type="warning"
            message="正查与反查有差异，以下为两种来源的记录。"
          />
        )}
        {drawer?.board &&
          !members.isLoading &&
          !members.data?.members?.length && (
            <Empty description="暂无同日成分记录" />
          )}
        {drawer?.board &&
          members.data?.members?.map((r) => (
            <p key={r.record_id + (r.board_code ?? "")}>
              {r.record_id}　{r.name ?? "—"}{"　"}
              {r.change_pct == null ? "—" : r.change_pct + "%"}
              {r.method === "reverse" && <Tag>个股反查</Tag>}
            </p>
          ))}
        {drawer?.rows?.map((r, i) => (
          <p key={i}>
            {/^(SH|SZ|BJ)\.\d{6}/.test(r) ? (
              <a href={"#/market/" + r.slice(0, 9)}>{r}</a>
            ) : (
              r
            )}
          </p>
        ))}
      </Drawer>
      </Flex>
    </PageFrame>
  );
}
