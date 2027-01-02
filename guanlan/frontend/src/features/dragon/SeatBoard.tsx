import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  BankOutlined,
  CalendarOutlined,
  FundOutlined,
  PieChartOutlined,
  StockOutlined,
  SwapOutlined,
} from "@ant-design/icons";
import {
  Button,
  Card,
  Empty,
  Flex,
  Tag,
  Tooltip,
  Typography,
  theme,
} from "antd";
import { loadThemeSettings } from "../../theme";
import type { Profile, RecordSeat, Seat } from "../overview/data";
import { fiveDay, percent } from "./Performance";
import { seatAlias, seatType } from "./seatType";
import { money } from "./radar";

type Props = {
  profile: Profile;
  matches: Seat[];
  history: RecordSeat[];
  inspect?: () => void;
  drill: (rows: Seat[]) => void;
  open: (row: RecordSeat) => void;
};

const signed = (n: number | null) =>
  n == null ? "—" : (n > 0 ? "+" : "") + format(n);
const format = (n: number) =>
  Math.abs(n) < 10000
    ? n.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) + "元"
    : money(n);

/** 按可核验披露日绘制正负柱，零轴上下共用比例，缺失日不补零。 */
function DailyNet({
  matches,
  drill,
}: {
  matches: Seat[];
  drill: Props["drill"];
}) {
  const days = new Map<string, number>();
  for (const r of matches) days.set(r.day, (days.get(r.day) ?? 0) + r.net);
  const points = [...days].sort(([a], [b]) => a.localeCompare(b)).slice(-7);
  const max = Math.max(1, ...points.map(([, n]) => Math.abs(n)));
  return (
    <Card
      size="small"
      title={
        <>
          <StockOutlined /> 每日净流入
        </>
      }
      extra={
        <Typography.Text type="secondary">
          最近 {points.length} 个可核验上榜日
        </Typography.Text>
      }
    >
      <div className="seat-plot">
        {points.map(([day, n]) => (
          <Tooltip key={day} title={day + " · " + signed(n)}>
            <button
              type="button"
              aria-label={day + " 净流入 " + signed(n) + " 查看明细"}
              onClick={() => drill(matches.filter((r) => r.day === day))}
            >
              <span className="seat-bar">
                <i
                  className={n > 0 ? "seat-in" : n < 0 ? "seat-out" : ""}
                  style={{
                    height: Math.max(2, (Math.abs(n) / max) * 46) + "%",
                    [n >= 0 ? "bottom" : "top"]: "50%",
                  }}
                />
              </span>
              <strong className={n > 0 ? "seat-in" : n < 0 ? "seat-out" : ""}>
                {signed(n)}
              </strong>
              <span>{day.slice(5)}</span>
            </button>
          </Tooltip>
        ))}
      </div>
    </Card>
  );
}

/** 资金汇总仅使用完整单日记录，最近参与保留单边披露和原始日期。 */
export function SeatBoard({
  profile: p,
  matches,
  history,
  inspect,
  drill,
  open,
}: Props) {
  const { token } = theme.useToken();
  const cn = loadThemeSettings().colorScheme === "cn";
  const buy = matches.reduce((v, r) => v + r.buy, 0),
    sell = matches.reduce((v, r) => v + r.sell, 0);
  const total = buy + sell;
  const net = matches.length ? matches.reduce((v, r) => v + r.net, 0) : null;
  const rate = fiveDay(p);
  const recent = history.slice(-5).reverse();
  const alias = seatAlias(p.label);
  return (
    <section
      aria-label="席位看板"
      className="seat-board"
      style={
        {
          "--in": cn ? token.colorErrorActive : token.colorSuccessActive,
          "--out": cn ? token.colorSuccessActive : token.colorErrorActive,
        } as React.CSSProperties
      }
    >
      <Card size="small">
        <Flex align="center" gap={10} wrap>
          <BankOutlined className="seat-emblem" />
          <div style={{ flex: "1 1 175px", minWidth: 0 }}>
            <Flex align="center" wrap gap={6}>
              <strong className="seat-identity">{alias || p.name}</strong>
              <Tag color="blue">{seatType(p.label, p.name) || "待标注"}</Tag>
            </Flex>
            <Typography.Text type="secondary">
              {p.code}
              {p.automatic ? " · 自动识别" : ""}
              {alias ? " · " + p.name : ""}
            </Typography.Text>
          </div>
          {inspect && (
            <Button onClick={inspect} icon={<FundOutlined />}>
              详细分析
            </Button>
          )}
        </Flex>
        <div className="seat-numbers">
          <div>
            <CalendarOutlined /> 活跃日<strong>{p.active} 天</strong>
          </div>
          <div>
            <StockOutlined /> 参与股票<strong>{p.stocks} 只</strong>
          </div>
          <div>
            <SwapOutlined /> 净买次数
            <strong>{p.known ? p.buys + " 次" : "—"}</strong>
          </div>
          <div>
            <PieChartOutlined /> 5 日胜率
            <strong>{percent(rate?.positive)}</strong>
          </div>
        </div>
        <Flex wrap gap={8} justify="space-between">
          <span>
            窗口净流入　
            <b className={!net ? "" : net > 0 ? "seat-in" : "seat-out"}>
              {signed(net)}
            </b>
          </span>
          <Typography.Text type="secondary">
            可核验 {p.known} / {p.count} 条 · 胜率样本 {rate?.samples ?? 0} 个
          </Typography.Text>
        </Flex>
        {matches.length > 0 && (
          <>
            <div
              className="seat-ratio"
              style={{ background: total ? "var(--out)" : undefined }}
            >
              <div style={{ width: (total ? (100 * buy) / total : 0) + "%" }} />
            </div>
            <Flex justify="space-between" wrap gap={6}>
              <span className="seat-in">
                <ArrowUpOutlined /> 买入 {format(buy)}
              </span>
              <span className="seat-out">
                <ArrowDownOutlined /> 卖出 {format(sell)}
              </span>
            </Flex>
          </>
        )}
      </Card>
      {matches.length > 0 ? (
        <DailyNet matches={matches} drill={drill} />
      ) : (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="当前窗口暂无可核验的双向金额"
        />
      )}
      <Card
        size="small"
        title={
          <>
            <SwapOutlined /> 最近交易
          </>
        }
        extra={
          <Typography.Text type="secondary">最近上榜 {p.day}</Typography.Text>
        }
      >
        {recent.map((r, i) => (
          <button
            key={r.symbol + r.day + i}
            className="seat-trade"
            onClick={() => open(r)}
          >
            <span>{r.day.slice(5)}</span>
            <b>
              {r.stock_name || "名称缺失"} {r.symbol}
            </b>
            <span className={!r.net ? "" : r.net > 0 ? "seat-in" : "seat-out"}>
              {r.net == null
                ? "金额不全"
                : r.net > 0
                  ? "净买"
                  : r.net < 0
                    ? "净卖"
                    : "持平"}
              　{signed(r.net)}
            </span>
          </button>
        ))}
        {!recent.length &&
          (p.recent?.length ? (
            p.recent.map((r) => (
              <a
                key={r.symbol}
                className="seat-trade"
                href={"#/market/" + r.symbol}
              >
                <span>{r.day.slice(5)}</span>
                <b>
                  {r.name || "名称缺失"} {r.symbol}
                </b>
                <span>{signed(r.net)}</span>
              </a>
            ))
          ) : (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="暂无交易记录"
            />
          ))}
      </Card>
    </section>
  );
}
