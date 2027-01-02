import { CollectSelected } from "../../components/CollectSelected";
import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  DatePicker,
  Drawer,
  Flex,
  Input,
  Select,
  Segmented,
  Table,
  Tag,
  Typography,
  type TableColumnsType,
} from "antd";
import dayjs from "dayjs";
import { useQuery } from "@tanstack/react-query";
import { request } from "../../api";
import type { WatchlistResponse } from "../../types";
import { DragonPage } from "../../pages/DragonPage";
import { PageFrame } from "../shared/PageFrame";
import { RadarOverview } from "./RadarOverview";
import {
  label,
  money,
  pct,
  type Listing,
  type Radar,
  type Seat,
} from "./radar";
import "./radar.css";

const options = (values: string[]) =>
  values.map((value) => ({ value, label: value }));
const filters = [
  "全部",
  "净买入",
  "净卖出",
  "重复上榜",
  "关注命中",
  "我的自选",
  "机构专用",
  "股通专用",
  "外资",
  "券商自营",
  "游资标注",
  "量化标注",
  "营业部",
  "区间",
  "金额冲突",
];
const signed = (n: number | null, format: typeof pct) => (
  <span style={{ color: !n ? undefined : n > 0 ? "#db4444" : "#149968" }}>
    {format(n)}
  </span>
);
type Props = {
  view: string;
  open: (r: {
    symbol: string;
    name?: string | null;
    day?: string | null;
  }) => void;
};
/** 研究入口共享页面规范，复盘仅统计冻结版本。 */
export function ResearchPage(props: Props) {
  const tabs = {
    activeKey: props.view,
    onChange: (key: string) => {
      window.location.hash = "/dragon/" + key;
    },
    items: [
      { key: "tracking", label: "个股追踪" },
      { key: "picks", label: "量化精选" },
      { key: "review", label: "推荐复盘" },
    ],
  };
  if (props.view === "overview" || props.view === "tracking")
    return (
      <Listings
        {...props}
        tabs={props.view === "tracking" ? tabs : undefined}
      />
    );
  return (
    <PageFrame title="龙虎榜跟踪" tabs={tabs}>
      <DragonPage key={props.view} active review={props.view === "review"} />
    </PageFrame>
  );
}

function Listings({
  view,
  open,
  tabs,
}: Props & { tabs?: import("../shared/PageFrame").PageProps["tabs"] }) {
  const dashboard = view === "overview",
    tracking = !dashboard;
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Shanghai",
  }).format(new Date());
  const [mode, setMode] = useState("最近披露");
  const [custom, setCustom] = useState("");
  const day =
    mode === "今天"
      ? today
      : mode === "昨天"
        ? dayjs(today).subtract(1, "day").format("YYYY-MM-DD")
        : custom;
  function chooseDate(value: string, date = "") {
    setPicked([]);
    setMode(value);
    setCustom(date);
  }
  const showQuotes = dashboard && (!day || day === today);
  const [picked, setPicked] = useState<string[]>([]);
  const [market, setMarket] = useState("全部市场"),
    [kind, setKind] = useState("全部"),
    [keyword, setKeyword] = useState(""),
    [selected, setSelected] = useState<Listing>();
  const params = new URLSearchParams();
  if (day) params.set("day", day);
  if (market !== "全部市场") params.set("market", market);
  const q = useQuery({
    queryKey: ["dragon", "radar", market, day],
    queryFn: () => request<Radar>("dragon/radar?" + params),
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const quotes = useQuery({
    queryKey: ["dragon", "quotes"],
    enabled: showQuotes,
    queryFn: () => request<WatchlistResponse>("watchlist"),
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const signals = (quotes.data?.items ?? []).filter(
    (r) =>
      (market === "全部市场" || r.market === market) &&
      r.price_source === "snapshot" &&
      r.latest_day === today &&
      Math.abs(r.change_pct ?? 0) >= 7,
  );
  const data = q.data;
  const rows = (data?.rows ?? []).filter(
    (r) => tracking || r.day === data?.day,
  );
  const shown = rows
    .filter(
      (r) =>
        (kind === "全部" ||
          r.kinds.includes(kind) ||
          r.window.includes(kind) ||
          (
            {
              净买入: (r.net ?? 0) > 0,
              净卖出: (r.net ?? 0) < 0,
              重复上榜: r.hits > 1,
              我的自选: r.watch,
              关注命中: r.follow || r.watch,
            } as Record<string, boolean>
          )[kind]) &&
        [
          label(r),
          r.industry,
          ...r.reasons,
          ...r.seats.flatMap((s) => [s.code, s.name, s.alias]),
        ]
          .join(" ")
          .toLowerCase()
          .includes(keyword.trim().toLowerCase()),
    )
    .sort(
      (a, b) =>
        b.day.localeCompare(a.day) ||
        (b.net ?? -Infinity) - (a.net ?? -Infinity),
    );
  const columns: TableColumnsType<Listing> = [
    {
      title: "股票",
      fixed: "left",
      width: 188,
      ellipsis: true,
      render: (_, r) => (
        <Button
          type="link"
          style={{ padding: 0 }}
          onClick={() => setSelected(r)}
        >
          {r.watch ? "★ " : ""}
          {label(r)}
        </Button>
      ),
    },
    ...(tracking ? [{ title: "上榜日期", dataIndex: "day", width: 110 }] : []),
    { title: "涨跌幅", width: 84, render: (_, r) => signed(r.change, pct) },
    {
      title: "单日净额",
      width: 108,
      sorter: (a, b) => (a.net ?? -Infinity) - (b.net ?? -Infinity),
      render: (_, r) => signed(r.net, money),
    },
    {
      title: "上榜次数",
      width: 86,
      dataIndex: "hits",
      sorter: (a, b) => a.hits - b.hits,
    },
    ...(tracking
      ? [
          {
            title: "再次出现席位",
            width: 145,
            ellipsis: true,
            render: (_: unknown, r: Listing) => r.repeat.join("、") || "—",
          },
          ...[1, 3, 5, 10].map((n, i) => ({
            title: "T+" + n,
            width: 85,
            render: (_: unknown, r: Listing) => signed(r.gains[i], pct),
          })),
        ]
      : [
          {
            title: "当日行业",
            width: 120,
            ellipsis: true,
            render: (_: unknown, r: Listing) => r.industry || "—",
          },
        ]),
    {
      title: "上榜原因",
      width: 210,
      ellipsis: true,
      render: (_, r) => r.reasons.join("、"),
    },
    { title: "披露窗口", width: 102, dataIndex: "window" },
    {
      title: "席位类型",
      width: 175,
      ellipsis: true,
      render: (_, r) => r.kinds.join("、") || "—",
    },
    { title: "成交额", width: 104, render: (_, r) => money(r.amount) },
    { title: "换手率", width: 88, render: (_, r) => pct(r.turnover) },
  ];
  return (
    <PageFrame
      title={dashboard ? "龙虎榜总览" : "龙虎榜跟踪"}
      tabs={tabs}
      tags={
        data && (
          <Tag color="blue">
            {day ? "观察日" : rows.length ? "最近披露" : "暂无披露 · 截至"}{" "}
            {data.day}
          </Tag>
        )
      }
      actions={
        <Button
          loading={q.isFetching}
          onClick={() => {
            void q.refetch();
            if (showQuotes) void quotes.refetch();
          }}
        >
          刷新
        </Button>
      }
      filters={
        dashboard ? (
          <>
            <Segmented
              aria-label="披露日期"
              options={["最近披露", "今天", "昨天"]}
              value={mode}
              onChange={(value) => chooseDate(String(value))}
            />
            <DatePicker
              aria-label="指定日期"
              placeholder="指定日期"
              value={custom ? dayjs(custom) : null}
              disabledDate={(d) => d.format("YYYY-MM-DD") > today}
              onChange={(d) =>
                chooseDate(d ? "指定日期" : "最近披露", d?.format("YYYY-MM-DD"))
              }
            />
          </>
        ) : (
          <>
            <Select
              value={market}
              onChange={setMarket}
              options={options(["全部市场", "SH", "SZ", "BJ"])}
              style={{ width: 115 }}
            />
            <DatePicker
              placeholder="最新披露"
              value={day ? dayjs(day) : null}
              disabledDate={(d) => d.format("YYYY-MM-DD") > today}
              onChange={(d) => chooseDate("指定日期", d?.format("YYYY-MM-DD"))}
            />
            <Select
              value={kind}
              style={{ width: 126 }}
              onChange={setKind}
              options={options(filters)}
            />
            <Input
              allowClear
              style={{ width: 260 }}
              placeholder="股票、原因、行业或席位"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
            />
          </>
        )
      }
      onReset={
        dashboard
          ? undefined
          : () => {
              setMarket("全部市场");
              chooseDate("最近披露");
              setKind("全部");
              setKeyword("");
            }
      }
    >
      <Flex vertical gap={12} className="dragon-research">
        {q.error && <Alert type="error" message={q.error.message} />}
        {showQuotes && (
          <Alert
            type="info"
            showIcon
            message={
              <Flex wrap align="center" gap={8}>
                自选异动 · 今日快照涨跌幅绝对值 ≥ 7%（仅观察，未确认上榜）
                {signals.length
                  ? signals.map((r) => (
                      <a key={r.symbol} onClick={() => open(r)}>
                        {r.name || "名称缺失"} {r.symbol} {r.change_pct}%{" "}
                        {r.quote_at?.slice(11, 16)}
                      </a>
                    ))
                  : quotes.error
                    ? "快照读取失败"
                    : "暂无匹配快照"}
              </Flex>
            }
          />
        )}
        {data && (
          <Typography.Text type="secondary">
            {Object.entries(data.coverage)
              .map(
                ([m, c]) =>
                  m +
                  " " +
                  (c.count ? c.count + " 只" : "当日无记录") +
                  " · " +
                  c.days +
                  " 个开市日",
              )
              .join("　｜　")}
            　上榜次数按窗口内截至该行日期统计。
            {tracking
              ? "T+ 为截至观察日的累计涨跌幅，缺价或未到期显示 —。"
              : "区间、冲突及缺失金额不计入单日净额。"}
          </Typography.Text>
        )}
        {dashboard && data && (
          <RadarOverview
            data={data}
            rows={rows}
            select={setSelected}
            date={(date) => chooseDate("指定日期", date)}
          />
        )}
        <Card
          size="small"
          title={
            (tracking ? "近 20 个开市日" : "当日上榜") +
            " · " +
            shown.length +
            " 条"
          }
        >
          <CollectSelected
            origin="dragon"
            symbols={shown
              .filter((r) => picked.includes(r.day + r.symbol))
              .map((r) => r.symbol)}
            clear={() => setPicked([])}
          />
          <Table<Listing>
            key={day + market}
            rowSelection={{
              selectedRowKeys: picked,
              onChange: (keys) => setPicked(keys.map(String)),
            }}
            size="small"
            loading={q.isLoading}
            rowKey={(r) => r.day + r.symbol}
            columns={columns}
            dataSource={shown}
            scroll={{ x: "max-content" }}
            pagination={{ defaultPageSize: 20, hideOnSinglePage: true }}
            onRow={(r) => ({
              onClick: () => setSelected(r),
              style: { cursor: "pointer" },
            })}
          />
        </Card>
      </Flex>
      <Drawer
        width={720}
        open={!!selected}
        title={selected && label(selected) + " · " + selected.day}
        onClose={() => setSelected(undefined)}
        extra={
          <Button onClick={() => selected && open(selected)}>个股详情</Button>
        }
      >
        {selected && (
          <Flex vertical gap={14}>
            <strong>{selected.reasons.join("、")}</strong>
            <Flex wrap gap={14}>
              <Tag>{selected.window}</Tag>买入 {money(selected.buy)}　卖出{" "}
              {money(selected.sell)}　净额 {signed(selected.net, money)}
            </Flex>
            <Table<Seat>
              size="small"
              pagination={false}
              dataSource={selected.seats}
              rowKey={(s) =>
                JSON.stringify(s.details) + s.name + s.window + s.code
              }
              scroll={{ x: 630 }}
              columns={[
                {
                  title: "席位 / 研究标注",
                  width: 230,
                  render: (_, s) => (
                    <>
                      {s.name} {s.code} {s.alias && <Tag>{s.alias}</Tag>}
                    </>
                  ),
                },
                {
                  title: "排名",
                  render: (_, s) =>
                    s.window +
                    " " +
                    s.details
                      .map((d) => (d.side === "buy" ? "买" : "卖") + d.rank)
                      .join("、"),
                },
                { title: "买入", render: (_, s) => money(s.buy) },
                { title: "卖出", render: (_, s) => money(s.sell) },
                { title: "净额", render: (_, s) => signed(s.net, money) },
              ]}
            />
            <Typography.Text type="secondary">
              标注仅供研究。席位重复出现不能证明持仓或交易人身份。未披露的方向不补零。
            </Typography.Text>
          </Flex>
        )}
      </Drawer>
    </PageFrame>
  );
}
