import { PageFrame } from "../features/shared/PageFrame";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ProTable, type ProColumns } from "@ant-design/pro-components";
import {
  Alert,
  App,
  Button,
  Checkbox,
  Empty,
  Input,
  Modal,
  Select,
  Space,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import { SearchOutlined, StarFilled, StarOutlined } from "@ant-design/icons";
import { queryClient, request } from "../api";
import type { PriceColorScheme } from "../types";

const categories = {
  markets: "市场",
  boards: "上市板块",
  industries: "行业",
  concepts: "概念",
  indices: "指数成分",
};
type Category = keyof typeof categories;
const toggles = {
  watched: "仅看自选",
  exclude_st: "排除 ST",
  exclude_suspended: "排除停牌",
};
type Filters = Partial<
  Record<Category, string[]> & Record<keyof typeof toggles, boolean>
>;
const markets: Record<string, string> = {
  SH: "沪市",
  SZ: "深市",
  BJ: "北交所",
};
const metrics = {
  last: "最新价",
  change_pct: "涨跌幅",
  change: "涨跌额",
  cum_amount: "成交额",
  turnover: "换手率",
  pe_ttm: "PE (TTM)",
  pb: "PB",
  market_cap: "总市值",
  float_cap: "流通市值",
  cum_volume: "成交量（股）",
  amplitude: "振幅",
  open: "今开",
  prev_close: "昨收",
  high: "最高",
  low: "最低",
};
type Metric = keyof typeof metrics;
type Stock = Record<Metric, number | null> & {
  symbol: string;
  name: string;
  market: string;
  board: string;
  list_date: string | null;
  industries: string[];
  concepts: string[];
  indices: string[];
  watched: boolean;
  status: string | null;
  quote_at: string | null;
};
type Result = {
  rows: Stock[];
  total: number;
  quoted: number;
  options: Record<"industries" | "concepts" | "indices", string[]>;
  groups: { id: number; name: string }[];
};
const defaults = { page: 1, size: 50, sort: "symbol", descending: false };
const time = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

function format(key: Metric, n: number | null) {
  if (n == null) return "—";
  if (["change_pct", "amplitude", "turnover"].includes(key))
    return (n * 100).toFixed(2) + "%";
  if (["market_cap", "float_cap", "cum_amount", "cum_volume"].includes(key)) {
    if (n >= 1e8) return (n / 1e8).toFixed(2) + "亿";
    if (n >= 1e4) return (n / 1e4).toFixed(2) + "万";
    return n.toLocaleString("zh-CN");
  }
  return n.toFixed(2);
}

/** 查询本地最新行情。只有用户进入详情后才加载该股历史和研究数据。 */
export function StocksPage({
  active,
  colorScheme,
  onOpenStock,
  onJobs,
}: {
  active: boolean;
  colorScheme: PriceColorScheme;
  onOpenStock: (row: Stock) => void;
  onJobs: () => void;
}) {
  const { message } = App.useApp();
  const [input, setInput] = useState("");
  const [filters, setFilters] = useState<Filters>({});
  const [query, setQuery] = useState({
    ...defaults,
    keyword: "",
    filters: {} as Filters,
  });
  const [selection, setSelection] = useState<string[]>([]);
  const [groupIds, setGroupIds] = useState<number[]>([]);
  const [open, setOpen] = useState(false);
  const { data, isFetching, error, refetch } = useQuery({
    queryKey: ["stocks", query],
    enabled: active,
    refetchInterval: active ? 60000 : false,
    queryFn: () => {
      const { filters, ...rest } = query;
      return request<Result>("stocks/search", "POST", { ...rest, ...filters });
    },
    placeholderData: (previous) => previous,
  });
  const update = useMutation({
    mutationFn: ({
      symbols,
      remove,
      groups = [],
    }: {
      symbols: string[];
      remove?: boolean;
      groups?: number[];
    }) =>
      remove
        ? request("watchlist/items/" + symbols[0], "DELETE")
        : request("watchlist/items", "POST", { symbols, group_ids: groups }),
    onSuccess: (_, vars) => {
      message.success(vars.remove ? "已移入自选归档" : "已加入自选");
      setOpen(false);
      setSelection([]);
      setGroupIds([]);
      for (const key of [
        "stocks",
        "watchlist",
        "workspace",
        "stock-overview",
        "watchlist-search",
      ])
        void queryClient.invalidateQueries({ queryKey: [key] });
      if (
        vars.remove &&
        query.filters.watched &&
        data?.rows.length === 1 &&
        query.page > 1
      )
        setQuery({ ...query, page: query.page - 1 });
    },
    onError: (err) => message.error(err.message),
  });
  function apply() {
    setQuery({ ...query, filters, keyword: input.trim(), page: 1 });
    setSelection([]);
  }
  function reset() {
    setInput("");
    setFilters({});
    setQuery({ ...defaults, keyword: "", filters: {} });
    setSelection([]);
  }
  const sort = (key: string) => ({
    sorter: true,
    sortOrder:
      query.sort === key
        ? query.descending
          ? ("descend" as const)
          : ("ascend" as const)
        : null,
  });
  const labels = (row: Stock, field: "industries" | "concepts" | "indices") => {
    const values = row[field];
    if (!values.length) return "—";
    return (
      <Tooltip title={values.join("、")}>
        <Button
          size="small"
          type="link"
          onClick={() => {
            const next = { ...query.filters, [field]: [values[0]] };
            setFilters(next);
            setInput(query.keyword);
            setQuery({ ...query, filters: next, page: 1 });
            setSelection([]);
          }}
        >
          {values[0]}
          {values.length > 1 ? " +" + (values.length - 1) : ""}
        </Button>
      </Tooltip>
    );
  };
  const columns: ProColumns<Stock>[] = [
    {
      title: "自选",
      key: "watch",
      fixed: "left",
      width: 52,
      align: "center",
      render: (_, r) => (
        <Button
          size="small"
          type="text"
          aria-label={(r.watched ? "移出自选 " : "加入自选 ") + r.symbol}
          disabled={update.isPending}
          icon={
            r.watched ? (
              <StarFilled style={{ color: "#d48806" }} />
            ) : (
              <StarOutlined />
            )
          }
          onClick={() =>
            update.mutate({ symbols: [r.symbol], remove: r.watched })
          }
        />
      ),
    },
    {
      title: "股票 / 代码",
      dataIndex: "symbol",
      width: 154,
      fixed: "left",
      ...sort("symbol"),
      render: (_, r) => (
        <Typography.Link
          href={`#/market/${r.symbol}`}
          onClick={(event) => {
            event.preventDefault();
            onOpenStock(r);
          }}
        >
          <strong>{r.name || "未命名"}</strong>
          <br />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {r.symbol}
          </Typography.Text>
        </Typography.Link>
      ),
    },
    {
      title: "行业",
      dataIndex: "industries",
      width: 128,
      render: (_, r) => labels(r, "industries"),
    },
    ...(Object.keys(metrics) as Metric[]).map((key): ProColumns<Stock> => ({
      title: metrics[key],
      dataIndex: key,
      width: key === "cum_volume" ? 135 : 112,
      align: "right",
      ...sort(key),
      render: (_, r) => {
        const sign = Number(r.change_pct ?? r.change);
        const color =
          r[key] != null &&
          sign &&
          ["last", "change", "change_pct"].includes(key)
            ? sign > 0 === (colorScheme === "cn")
              ? "#cf1322"
              : "#13855f"
            : undefined;
        return (
          <span style={{ color, fontVariantNumeric: "tabular-nums" }}>
            {sign > 0 &&
            ["change", "change_pct"].includes(key) &&
            r[key] != null
              ? "+"
              : ""}
            {format(key, r[key])}
            {key === "last" && r.quote_at && (
              <Typography.Text
                type="secondary"
                style={{ display: "block", fontSize: 11 }}
                title={time.format(new Date(r.quote_at))}
              >
                {time.format(new Date(r.quote_at)).slice(5, 16)}
              </Typography.Text>
            )}
          </span>
        );
      },
    })),
    {
      title: "市场",
      dataIndex: "market",
      width: 80,
      render: (_, r) => markets[r.market],
    },
    { title: "上市板块", dataIndex: "board", width: 100 },
    {
      title: "概念",
      dataIndex: "concepts",
      render: (_, r) => labels(r, "concepts"),
    },
    {
      title: "指数成分",
      dataIndex: "indices",
      render: (_, r) => labels(r, "indices"),
    },
    {
      title: "上市日期",
      dataIndex: "list_date",
      width: 120,
      ...sort("list_date"),
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 95,
      render: (_, r) =>
        r.status === "S" ? (
          <Tag color="orange">停牌</Tag>
        ) : r.status === "00" || r.status === "0" ? (
          "正常"
        ) : (
          r.status || "—"
        ),
    },
    {
      title: "报价时间（上海）",
      dataIndex: "quote_at",
      width: 188,
      ...sort("quote_at"),
      render: (_, r) => (r.quote_at ? time.format(new Date(r.quote_at)) : "—"),
    },
  ];
  return (
    <PageFrame
      title="股票信息"
      actions={<Button onClick={onJobs}>配置全市场快照</Button>}
    >
      <div className="gl-list-filters" role="search" aria-label="股票信息筛选">
        <Space direction="vertical" size="middle" style={{ width: "100%" }}>
          <div
            style={{
              display: "grid",
              gridTemplateColumns:
                "repeat(auto-fit,minmax(min(148px,100%),1fr))",
              gap: 8,
            }}
          >
            <Input
              allowClear
              aria-label="股票搜索"
              placeholder="代码、名称或拼音"
              prefix={<SearchOutlined />}
              maxLength={64}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onPressEnter={apply}
            />
            {(Object.keys(categories) as Category[]).map((field) => (
              <Select
                key={field}
                mode="multiple"
                allowClear
                maxTagCount="responsive"
                aria-label={categories[field]}
                placeholder={categories[field]}
                optionFilterProp="label"
                value={filters[field] ?? []}
                options={(field === "markets"
                  ? Object.keys(markets)
                  : field === "boards"
                    ? ["主板", "创业板", "科创板", "北交所"]
                    : (data?.options[field] ?? [])
                ).map((value) => ({
                  label: field === "markets" ? markets[value] : value,
                  value,
                }))}
                onChange={(values) =>
                  setFilters({ ...filters, [field]: values })
                }
              />
            ))}
          </div>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
              flexWrap: "wrap",
            }}
          >
            <Space wrap>
              {(Object.keys(toggles) as (keyof typeof toggles)[]).map((k) => (
                <Checkbox
                  key={k}
                  checked={!!filters[k]}
                  onChange={(e) =>
                    setFilters({ ...filters, [k]: e.target.checked })
                  }
                >
                  {toggles[k]}
                </Checkbox>
              ))}
            </Space>
            <Space>
              <Button onClick={reset}>重置</Button>
              <Button type="primary" icon={<SearchOutlined />} onClick={apply}>
                查询
              </Button>
            </Space>
          </div>
        </Space>
      </div>
      {error && <Alert type="error" message={error.message} showIcon />}
      <ProTable<Stock>
        cardProps={false}
        rowKey="symbol"
        className="gl-stock-directory"
        size="small"
        headerTitle={
          <Space wrap>
            沪深京 A 股
            <Typography.Text type="secondary" style={{ fontSize: 13 }}>
              有报价 {data?.quoted ?? 0} / {data?.total ?? 0}
            </Typography.Text>
          </Space>
        }
        search={false}
        columns={columns}
        dataSource={data?.rows ?? []}
        loading={isFetching && !data}
        scroll={{ x: "max-content" }}
        options={{ reload: () => void refetch(), density: true, setting: true }}
        columnsState={{
          persistenceKey: "guanlan:stocks:columns:v1",
          persistenceType: "localStorage",
        }}
        rowSelection={{
          fixed: true,
          selectedRowKeys: selection,
          onChange: (keys) => setSelection(keys.map(String)),
        }}
        tableAlertRender={false}
        toolBarRender={() => [
          <Button
            key="add"
            disabled={!selection.length}
            onClick={() => setOpen(true)}
          >
            批量加入自选{selection.length ? " (" + selection.length + ")" : ""}
          </Button>,
        ]}
        pagination={{
          current: query.page,
          pageSize: query.size,
          total: data?.total ?? 0,
          pageSizeOptions: [20, 50, 100],
          showSizeChanger: true,
          showTotal: (n) => "共 " + n + " 只",
        }}
        onChange={(page, _, sorter, extra) => {
          const order = Array.isArray(sorter) ? sorter[0] : sorter;
          setSelection([]);
          setQuery({
            ...query,
            size: page.pageSize ?? query.size,
            page: extra.action === "sort" ? 1 : (page.current ?? 1),
            ...(extra.action === "sort"
              ? {
                  sort: order?.order ? String(order.field) : "symbol",
                  descending: order?.order === "descend",
                }
              : {}),
          });
        }}
        locale={{
          emptyText: (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="未找到股票，请调整条件或在「基础与市场」采集证券名录"
            />
          ),
        }}
      />
      <Modal
        title={"加入自选 · " + selection.length + " 只"}
        open={open}
        okText="加入自选"
        confirmLoading={update.isPending}
        onCancel={() => {
          setOpen(false);
          setGroupIds([]);
        }}
        onOk={() => update.mutate({ symbols: selection, groups: groupIds })}
      >
        <Select
          mode="multiple"
          style={{ width: "100%" }}
          aria-label="自选分组"
          placeholder="选择分组（可选）"
          options={data?.groups.map((g) => ({ value: g.id, label: g.name }))}
          value={groupIds}
          onChange={setGroupIds}
        />
      </Modal>
    </PageFrame>
  );
}
