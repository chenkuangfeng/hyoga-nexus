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
  Space,
  Table,
  Tag,
  Typography,
  type TableColumnsType,
} from "antd";
import dayjs from "dayjs";
import { useQuery } from "@tanstack/react-query";
import { request } from "../../api";
import { ListingDetail } from "./ListingDetail";
import { DragonPage } from "../../pages/DragonPage";
import { PageFrame } from "../shared/PageFrame";
import { RadarOverview } from "./RadarOverview";
import { label, money, pct, type Listing, type Radar } from "./radar";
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
  const [day, setDay] = useState("");
  const [start, setStart] = useState("");
  function chooseDate(end = "", from = "") {
    setPicked([]);
    setDay(end);
    setStart(from);
  }
  const [picked, setPicked] = useState<string[]>([]);
  const [market, setMarket] = useState("全部市场"),
    [kind, setKind] = useState("全部"),
    [keyword, setKeyword] = useState(""),
    [selected, setSelected] = useState<Listing>();
  const params = new URLSearchParams();
  if (dashboard) params.set("overview", "true");
  if (start) params.set("start", start);
  if (day) params.set("day", day);
  if (market !== "全部市场") params.set("market", market);
  const q = useQuery({
    queryKey: ["dragon", "radar", market, day, dashboard, start],
    queryFn: () => request<Radar>("dragon/radar?" + params),
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const data = q.data;
  const days = data?.days ?? [];
  const current = day || data?.day || "";
  const previous = days.filter((d) => d < current).at(-1);
  const next = days.find((d) => d > current);
  const rows = (data?.rows ?? []).filter(
    (r) => tracking || !!start || r.day === data?.day,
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
    ...(tracking || start
      ? [{ title: "上榜日期", dataIndex: "day", width: 110 }]
      : []),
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
        tracking &&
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
          }}
        >
          刷新
        </Button>
      }
      filters={
        dashboard ? (
          <>
            <Space.Compact>
              <Button disabled={!previous} onClick={() => chooseDate(previous)}>
                上一个
              </Button>
              <DatePicker
                aria-label="指定日期"
                allowClear={false}
                value={!start && current ? dayjs(current) : null}
                placeholder="选择单日"
                disabledDate={(d) => d.format("YYYY-MM-DD") > today}
                onChange={(d) => chooseDate(d?.format("YYYY-MM-DD"))}
              />
              <Button disabled={!next} onClick={() => chooseDate(next)}>
                下一个
              </Button>
            </Space.Compact>
            <DatePicker.RangePicker
              aria-label="汇总区间"
              defaultPickerValue={
                current
                  ? [dayjs(current), dayjs(current).add(1, "month")]
                  : undefined
              }
              placeholder={["汇总开始日", "汇总结束日"]}
              value={start ? [dayjs(start), dayjs(day)] : null}
              disabledDate={(d) => d.format("YYYY-MM-DD") > today}
              onChange={(v) =>
                chooseDate(
                  v?.[1]?.format("YYYY-MM-DD"),
                  v?.[0]?.format("YYYY-MM-DD"),
                )
              }
            />
            <Button onClick={() => chooseDate()}>最新交易日</Button>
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
              onChange={(d) => chooseDate(d?.format("YYYY-MM-DD"))}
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
              chooseDate();
              setKind("全部");
              setKeyword("");
            }
      }
    >
      <Flex vertical gap={12} className="dragon-research">
        {q.error && <Alert type="error" message={q.error.message} />}
        {tracking && data && (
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
            range={!!start}
            date={chooseDate}
          />
        )}
        <Card
          size="small"
          title={
            (tracking
              ? "近 20 个开市日"
              : start
                ? "区间上榜明细"
                : "当日上榜") +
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
            key={start + day + market}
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
        width={820}
        open={!!selected}
        title={selected && label(selected) + " · " + selected.day}
        onClose={() => setSelected(undefined)}
        extra={
          <Button onClick={() => selected && open(selected)}>个股详情</Button>
        }
      >
        {selected && (
          <ListingDetail
            listing={selected}
            select={(row) =>
              setSelected((active) => (active === selected ? row : active))
            }
          />
        )}
      </Drawer>
    </PageFrame>
  );
}
