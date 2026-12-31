import { Composite } from "../features/watchlist/Composite";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  App,
  Tabs,
  Alert,
  Checkbox,
  Modal,
  Button,
  Drawer,
  Dropdown,
  Empty,
  Form,
  Input,
  Popconfirm,
  Select,
  Space,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import {
  DeleteOutlined,
  EditOutlined,
  FolderAddOutlined,
  FolderOutlined,
  FundOutlined,
  EllipsisOutlined,
  PlusOutlined,
  SearchOutlined,
  StarFilled,
  SyncOutlined,
} from "@ant-design/icons";
import {
  PageContainer,
  ProCard,
  ProTable,
  type ProColumns,
} from "@ant-design/pro-components";
import { useMutation, useQuery } from "@tanstack/react-query";
import { datasetLabel } from "../collection";
import { useProgress } from "../components/JobProgress";
import { providerName } from "../providers";
import { queryClient, request } from "../api";
import {
  formatCompactNumber,
  formatPrice,
  formatRatioPct,
} from "../Market";
import type {
  PriceColorScheme,
  SecuritySuggestion,
  WatchlistGroup,
  WatchlistItem,
  WatchlistResponse,
} from "../types";

const MARKET_META: Record<string, { label: string; color: string }> = {
  SH: { label: "沪", color: "volcano" },
  SZ: { label: "深", color: "blue" },
  BJ: { label: "京", color: "purple" },
  HK: { label: "港", color: "cyan" },
};

const SYMBOL_RE = /^(?:(SH|SZ|BJ)\.[0-9]{6}|HK\.[0-9]{5})$/;

interface ArchivedStock {
  symbol: string;
  name: string;
  note: string;
  groups: string[];
  added_at: string;
  archived_at: string;
  latest_day: string | null;
}

interface WatchlistPageProps {
  colorScheme: PriceColorScheme;
  onOpenStock: (item: {
    symbol: string;
    name?: string | null;
    currency?: string | null;
    day?: string | null;
  }) => void;
  onGoToSchedules: () => void;
  onWatchlistMutated: () => void;
  onPurged: (symbol: string) => void;
}

type WatchlistRow = WatchlistItem & { technicalScore: number | null };

/**
 * 「我的分析 · 我的自选」主页面。
 * 紧凑聚焦股票实时行情与自定义分组，自动每 15 秒静默同步本地最新数据，并支持一键拉取实时快照。
 */
export function WatchlistPage({
  colorScheme,
  onOpenStock,
  onWatchlistMutated,
  onPurged,
}: WatchlistPageProps) {
  const { message, modal } = App.useApp();
  const [menuGroup, setMenuGroup] = useState<number | null>(null);
  const [archived, setArchived] = useState(false);
  const archive = useQuery({
    queryKey: ["watchlist", "archived"],
    queryFn: () => request<ArchivedStock[]>("watchlist/archived"),
    enabled: archived,
  });
  const [selectedGroup, setSelectedGroup] = useState<
    number | "all" | "ungrouped"
  >("all");
  const [marketFilter, setMarketFilter] = useState<string>("all");
  const [keyword, setKeyword] = useState("");

  // 右侧抽屉状态：添加自选、编辑个股分组/备注、新建/重命名分组
  const [addOpen, setAddOpen] = useState(false);
  const [addInput, setAddInput] = useState("");
  const [addGroupIds, setAddGroupIds] = useState<number[]>([]);
  const [addNote, setAddNote] = useState("");
  const [searchText, setSearchText] = useState("");

  const [editingItem, setEditingItem] = useState<WatchlistItem | null>(null);
  const [editName, setEditName] = useState("");
  const [editGroupIds, setEditGroupIds] = useState<number[]>([]);
  const [editNote, setEditNote] = useState("");

  const [groupDrawerOpen, setGroupDrawerOpen] = useState(false);
  const [editingGroup, setEditingGroup] = useState<WatchlistGroup | null>(null);
  const [groupName, setGroupName] = useState("");

  // 每 15 秒静默刷新本地最新行情与数据覆盖，切后台自动暂停
  const { data, isFetching, isError, refetch } = useQuery<WatchlistResponse | null>({
    queryKey: ["watchlist"],
    queryFn: () => request<WatchlistResponse>("watchlist"),
    enabled: !archived,
    refetchInterval: 15000,
    refetchIntervalInBackground: false,
  });

  const { data: suggestions } = useQuery<SecuritySuggestion[] | null>({
    queryKey: ["watchlist-search", searchText],
    enabled: addOpen && searchText.trim().length > 0,
    queryFn: () =>
      request<SecuritySuggestion[]>(
        `watchlist/search?q=${encodeURIComponent(searchText.trim())}&limit=15`,
      ),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({queryKey:["stocks"]});
    void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
    void queryClient.invalidateQueries({ queryKey: ["market"] });
    void queryClient.invalidateQueries({ queryKey: ["stock-overview"] });
    void queryClient.invalidateQueries({ queryKey: ["watchlist-search"] });
    onWatchlistMutated();
  };

  const [forceRefresh, setForceRefresh] = useState(false);
  const [syncItem, setSyncItem] = useState<WatchlistItem | null>(null);
  // null 表示默认全选，目录异步加载完成前不提交空范围。
  const [selection, setSelection] = useState<string[] | null>(null);
  // 单股预览由服务端按已保存的计划、市场和动态股票池计算。
  const preview = useQuery({
    queryKey: ["watchlist-plans", syncItem?.symbol],
    enabled: Boolean(syncItem),
    gcTime: 0,
    queryFn: () => request<Array<{
      code: string; name: string;
      items: Array<{dataset: string; source: string; years: number; rate: number; retries: number}>;
    }>>(`watchlist/items/${encodeURIComponent(syncItem!.symbol)}/plans`),
  });
  const options = (preview.data ?? []).map(({ code, name, items }) => ({
    value: code,
    available: items.map(item => item.dataset),
    disabled: !items.length,
    label: <span>{name}{!items.length && <Typography.Text type="secondary" style={{display:"block",fontSize:12}}>
      暂无适用的个股项目
    </Typography.Text>}</span>,
  }));
  const codes = options.filter((option) => !option.disabled).map(({ value }) => value);
  const selected = codes.filter((code) => selection === null || selection.includes(code));

  const syncDatasets = [...new Set(options
    .filter(option => selected.includes(option.value))
    .flatMap(option => option.available))];

  const collectStock = useMutation({
    mutationFn: ({ symbol, groups, force }: { symbol: string; groups: string[]; force: boolean }) =>
      request<{ job_id: number; reused: boolean }>(
        `watchlist/items/${encodeURIComponent(symbol)}/collect`,
        "POST",
        force ? { plans: groups, force } : { plans: groups },
      ),
    onSuccess: (result, { symbol }) => {
      setSyncItem(null);
      if (!result) return;
      message.success(
        `${symbol} ${result.reused ? "已有采集任务" : "已提交采集任务"} #${result.job_id}，可在任务中心查看进度`,
      );
      void queryClient.invalidateQueries({ queryKey: ["workspace"] });
    },
    onError: (error: Error) => message.error(error.message),
  });

  const [quoteTask, setQuoteTask] = useState<{ id: number; manual: boolean } | null>(null);
  const quoteProgress = useProgress(quoteTask?.id ?? 0, Boolean(quoteTask));
  const refreshQuotesMutation = useMutation({
    mutationFn: (symbols?: string[]) =>
      request<{ job_id: number | null; reused: boolean }>(
        "watchlist/refresh", "POST", symbols ? { symbols } : undefined,
      ),
    onSuccess: (res, symbols) => {
      if (!res?.job_id) {
        if (!symbols) message.info("当前没有可刷新的自选股");
        return;
      }
      setQuoteTask({ id: res.job_id, manual: !symbols });
      void queryClient.invalidateQueries({ queryKey: ["workspace"] });
    },
    onError: (e: Error) => message.error("行情同步失败，可手动重试。" + e.message),
  });

  // 与任务中心订阅同一个查询，收到终态后才刷新本地价格。
  useEffect(() => {
    if (!quoteTask) return;
    const state = quoteProgress.data?.state;
    if (quoteProgress.isError) {
      message.warning(`无法读取行情任务 #${quoteTask.id} 的进度，请在任务中心查看`);
      setQuoteTask(null);
      return;
    }
    if (!state || state === "queued" || state === "running") return;
    if (state === "succeeded") {
      if (quoteTask.manual) message.success("自选股最新行情已同步");
    } else {
      const label = state === "partial" ? "部分完成" : state === "cancelled" ? "已取消" : "失败";
      message.warning(`行情任务 #${quoteTask.id} ${label}，详情见任务中心`);
    }
    setQuoteTask(null);
    invalidate();
  }, [quoteTask, quoteProgress.data?.state, quoteProgress.isError]);

  // 每次进入页面只为缺价证券补取一次。失败后保留手动重试，避免轮询持续外发。
  const attempted = useRef(new Set<string>());
  const { mutate: refreshQuotes } = refreshQuotesMutation;
  const syncing = refreshQuotesMutation.isPending || Boolean(quoteTask);
  useEffect(() => {
    if (archived || !data || syncing) return;
    const missing = data.items.filter((item) => item.latest_close == null);
    const pending = missing.filter((item) => !attempted.current.has(item.symbol)).slice(0, 50);
    attempted.current = new Set(missing.map((item) => item.symbol).filter(
      (symbol) => attempted.current.has(symbol),
    ));
    if (!pending.length) return;
    const symbols = pending.map((item) => item.symbol);
    symbols.forEach((symbol) => attempted.current.add(symbol));
    refreshQuotes(symbols);
  }, [archived, data, syncing, refreshQuotes]);

  const addMutation = useMutation({
    mutationFn: (payload: {
      symbols: string[];
      group_ids: number[];
      note: string;
    }) =>
      request<{ added: number; total: number }>(
        "watchlist/items",
        "POST",
        payload,
      ),
    onSuccess: (res) => {
      message.success(
        res
          ? `已加入自选（新增 ${res.added} 只，共处理 ${res.total} 只）`
          : "已加入自选",
      );
      setAddOpen(false);
      setAddInput("");
      setAddGroupIds([]);
      setAddNote("");
      setSearchText("");
      invalidate();
    },
    onError: (e: Error) => message.error(e.message),
  });

  const updateItemMutation = useMutation({
    mutationFn: ({
      symbol,
      payload,
    }: {
      symbol: string;
      payload: { group_ids?: number[]; note?: string; name?: string };
    }) =>
      request(
        `watchlist/items/${encodeURIComponent(symbol)}`,
        "PATCH",
        payload,
      ),
    onSuccess: () => {
      message.success("已更新自选配置");
      setEditingItem(null);
      invalidate();
    },
    onError: (e: Error) => message.error(e.message),
  });

  const [purgeTarget, setPurgeTarget] = useState<ArchivedStock | null>(null);
  const purge = useMutation({
    mutationFn: (row: ArchivedStock) => request(
      `watchlist/archived/${encodeURIComponent(row.symbol)}?archived_at=${encodeURIComponent(row.archived_at)}`,
      "DELETE",
    ),
    onSuccess: (result, row) => {
      if (!result) return;
      message.destroy(`archive-${row.symbol}`);
      message.success(`${row.symbol} 的本地股票数据已彻底删除`);
      onPurged(row.symbol);
      setPurgeTarget(null);
      for (const key of ["stock-overview", "market"]) {
        queryClient.removeQueries({ queryKey: [key, row.symbol] });
      }
      queryClient.removeQueries({ queryKey: ["collection"], type: "inactive" });
      void queryClient.invalidateQueries({ queryKey: ["schedule-logs"] });
      invalidate();
    },
    onError: (e: Error) => {
      message.error(e.message);
      setPurgeTarget(null);
      invalidate();
    },
  });

  const restore = useMutation({
    mutationFn: (symbol: string) =>
      request("watchlist/items", "POST", { symbols: [symbol] }),
    onSuccess: (_, symbol) => {
      message.destroy(`archive-${symbol}`);
      message.success(`${symbol} 已恢复自选`);
      invalidate();
    },
    onError: (e: Error) => message.error(e.message),
  });

  const removeItemMutation = useMutation({
    mutationFn: (symbol: string) =>
      request(`watchlist/items/${encodeURIComponent(symbol)}`, "DELETE"),
    onSuccess: (_, symbol) => {
      message.success({
        key: `archive-${symbol}`,
        duration: 8,
        content: <Space>
          {symbol} 已移出自选
          <Button type="link" size="small" onClick={() => {
            message.destroy(`archive-${symbol}`);
            restore.mutate(symbol);
          }}>撤销</Button>
        </Space>,
      });
      invalidate();
    },
    onError: (e: Error) => message.error(e.message),
  });

  const saveGroupMutation = useMutation({
    mutationFn: ({ id, name }: { id?: number; name: string }) =>
      id
        ? request<WatchlistGroup>(`watchlist/groups/${id}`, "PATCH", { name })
        : request<WatchlistGroup>("watchlist/groups", "POST", { name }),
    onSuccess: () => {
      message.success(editingGroup ? "分组已重命名" : "自定义分组已创建");
      setGroupDrawerOpen(false);
      setEditingGroup(null);
      setGroupName("");
      invalidate();
    },
    onError: (e: Error) => message.error(e.message),
  });

  const deleteGroupMutation = useMutation({
    mutationFn: (id: number) => request(`watchlist/groups/${id}`, "DELETE"),
    onSuccess: (_, deletedId) => {
      message.success("已删除分组，自选股已保留在「全部自选」");
      if (selectedGroup === deletedId) setSelectedGroup("all");
      invalidate();
    },
    onError: (e: Error) => message.error(e.message),
  });

  const groups = data?.groups ?? [];
  const items = data?.items ?? [];
  // 与自选排名共用同一评分日，避免逐股读取历史或混用不同日期。
  const composite = useQuery({
    queryKey:["workbench","latest-scores",items.map(i=>i.symbol)],
    enabled: !archived && items.length>0,
    queryFn: async()=>new Map((await request<{symbol:string,day:string,total:number|null,quant:number|null,coverage:number}[]>("watchlist/composite")??[]).map(r=>[r.symbol,r])),
  });
  const scores = useQuery({
    queryKey: ["scores", "watchlist", items.map((item) => item.symbol)],
    enabled: !archived && items.length > 0,
    refetchInterval: 60000,
    queryFn: async () => {
      const result = await request<{
        tradeDate: string | null;
        items: { stockCode: string; totalScore: number | null }[];
      }>("scores/query", "POST", { details: false, limit: 10000 });
      return {
        day: result?.tradeDate,
        bySymbol: new Map(result?.items.map((row) => [row.stockCode, row.totalScore])),
      };
    },
  });
  const groupMap = useMemo(
    () =>
      Object.fromEntries(groups.map((g) => [g.id, g])) as Record<
        number,
        WatchlistGroup
      >,
    [groups],
  );

  const ungroupedCount = useMemo(
    () => items.filter((item) => item.group_ids.length === 0).length,
    [items],
  );

  const parsedSymbols = useMemo(
    () => [
      ...new Set(
        addInput
          .toUpperCase()
          .split(/[\s,，;；、]+/)
          .filter(Boolean),
      ),
    ],
    [addInput],
  );
  const invalidSymbol = parsedSymbols.find((s) => !SYMBOL_RE.test(s));

  const filteredItems = useMemo(() => {
    const q = keyword.trim().toUpperCase();
    return items.filter((item) => {
      if (selectedGroup === "ungrouped" && item.group_ids.length > 0) {
        return false;
      }
      if (
        typeof selectedGroup === "number" &&
        !item.group_ids.includes(selectedGroup)
      ) {
        return false;
      }
      if (marketFilter !== "all" && item.market !== marketFilter) return false;
      if (
        q &&
        !item.symbol.toUpperCase().includes(q) &&
        !item.name.toUpperCase().includes(q) &&
        !item.note.toUpperCase().includes(q)
      ) {
        return false;
      }
      return true;
    }).map((item) => ({
      ...item,
      technicalScore: scores.data?.bySymbol.get(item.symbol) ?? null,
    }));
  }, [items, selectedGroup, marketFilter, keyword, scores.data]);

  const upColor = colorScheme === "cn" ? "#cf1322" : "#13855f";
  const downColor = colorScheme === "cn" ? "#13855f" : "#cf1322";
  const signColor = (v: number | null | undefined) =>
    v == null ? undefined : v > 0 ? upColor : v < 0 ? downColor : undefined;

  const openEditDrawer = (item: WatchlistItem) => {
    setEditingItem(item);
    setEditName(item.alias);
    setEditGroupIds(item.group_ids);
    setEditNote(item.note);
  };

  const openGroupDrawer = (group?: WatchlistGroup) => {
    setEditingGroup(group ?? null);
    setGroupName(group?.name ?? "");
    setGroupDrawerOpen(true);
  };

  const appendSuggestionSymbol = (symbol: string) => {
    const current = new Set(parsedSymbols);
    current.add(symbol);
    setAddInput([...current].join(", "));
  };

  const columns: ProColumns<WatchlistRow>[] = [
    {
      title: "股票",
      key: "stock",
      fixed: "left",
      width: 185,
      render: (_, item) => {
        const mk = MARKET_META[item.market] ?? {
          label: item.market,
          color: "default",
        };
        return (
          <div>
            <Space size={6} align="center">
              <Tag color={mk.color} style={{ marginInlineEnd: 0 }}>
                {mk.label}
              </Tag>
              <Button
                type="link"
                style={{ padding: 0, height: "auto", fontWeight: 600 }}
                onClick={() =>
                  onOpenStock({
                    symbol: item.symbol,
                    name: item.name || null,
                    currency: item.currency,
                    day: item.latest_day,
                  })
                }
              >
                {item.name || item.symbol}
              </Button>
              {item.status === "S" && (
                <Tag color="warning" style={{ marginInlineEnd: 0 }}>
                  停牌
                </Tag>
              )}
            </Space>
            <div style={{ marginTop: 2 }}>
              <Typography.Text
                type="secondary"
                className="gl-tabular"
                style={{ fontSize: 12 }}
              >
                {item.symbol}
              </Typography.Text>
            </div>
          </div>
        );
      },
    },
    {
      title: "技术评估分",
      key: "technicalScore",
      tooltip: scores.data?.day ? `评分日期 ${scores.data.day}` : "当前版本最近评分日的技术综合分",
      align: "right",
      width: 150,
      defaultSortOrder: "descend",
      sorter: (a, b) => (a.technicalScore ?? -1) - (b.technicalScore ?? -1),
      render: (_, item) => (
        <span className="gl-tabular">
          {item.technicalScore?.toFixed(2) ?? "—"}
        </span>
      ),
    },
    {
      title: "综合 / 量化",
      key: "compositeScore",
      width: 144,
      align:"right",
      tooltip:"同一最近评分日 · 点击上方综合评分批量计算。AI 评分待接入。",
      render:(_,item)=>{
        const score=composite.data?.get(item.symbol)
        return score?<span title={score.day+" · 覆盖 "+score.coverage+"%"}>{score.total?.toFixed(2)??"—"} / {score.quant?.toFixed(2)??"—"}</span>:"—"
      },
    },
    {
      title: "最新价",
      key: "price",
      align: "right",
      width: 120,
      sorter: (a, b) => (a.latest_close ?? -Infinity) - (b.latest_close ?? -Infinity),
      render: (_, item) => {
        const timeLabel = item.quote_at
          ? `${item.latest_day?.slice(5)} ${new Date(item.quote_at).toLocaleTimeString("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit" })}`
          : syncing ? "同步中" : "待同步";
        return (
          <div className="gl-tabular">
            <Typography.Text
              strong
              style={{
                fontSize: 15,
                color: signColor(item.change_pct),
              }}
            >
              {formatPrice(item.latest_close, item.currency)}
            </Typography.Text>
            <div>
              <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                {timeLabel}
              </Typography.Text>
            </div>
          </div>
        );
      },
    },
    {
      title: "涨跌幅 / 额",
      key: "change",
      align: "right",
      width: 118,
      sorter: (a, b) => (a.change_pct ?? -Infinity) - (b.change_pct ?? -Infinity),
      render: (_, item) => {
        const pct = item.change_pct;
        const chg = item.change;
        const color = signColor(pct ?? chg);
        return (
          <div className="gl-tabular">
            <Typography.Text strong style={{ color }}>
              {pct == null ? "—" : `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`}
            </Typography.Text>
            <div>
              <Typography.Text style={{ fontSize: 12, color }} type={color ? undefined : "secondary"}>
                {chg == null
                  ? "—"
                  : `${chg > 0 ? "+" : ""}${formatPrice(chg, item.currency)}`}
              </Typography.Text>
            </div>
          </div>
        );
      },
    },
    {
      title: "今开 / 最高 / 最低",
      key: "ohl",
      align: "right",
      width: 168,
      render: (_, item) => (
        <div className="gl-tabular" style={{ fontSize: 12 }}>
          <div>
            <Typography.Text type="secondary">开 </Typography.Text>
            <span>{formatPrice(item.open, item.currency)}</span>
            <Typography.Text type="secondary" style={{ marginLeft: 8 }}>
              昨{" "}
            </Typography.Text>
            <span>{formatPrice(item.prev_close, item.currency)}</span>
          </div>
          <div>
            <Typography.Text type="secondary">高 </Typography.Text>
            <span>{formatPrice(item.high, item.currency)}</span>
            <Typography.Text type="secondary" style={{ marginLeft: 8 }}>
              低{" "}
            </Typography.Text>
            <span>{formatPrice(item.low, item.currency)}</span>
          </div>
        </div>
      ),
    },
    {
      title: "成交量 / 成交额",
      key: "vol_amt",
      align: "right",
      width: 132,
      sorter: (a, b) => (a.amount ?? -Infinity) - (b.amount ?? -Infinity),
      render: (_, item) => (
        <div className="gl-tabular" style={{ fontSize: 12 }}>
          <div>
            <Tooltip
              title={
                item.volume != null
                  ? `${Number(item.volume).toLocaleString()} 股`
                  : undefined
              }
            >
              <span>{formatCompactNumber(item.volume)}</span>
            </Tooltip>
          </div>
          <div>
            <Tooltip
              title={
                item.amount != null
                  ? `${Number(item.amount).toLocaleString()} ${item.currency}`
                  : undefined
              }
            >
              <Typography.Text type="secondary">
                {formatCompactNumber(item.amount)}
              </Typography.Text>
            </Tooltip>
          </div>
        </div>
      ),
    },
    {
      title: "换手 / 估值",
      key: "turnover_val",
      align: "right",
      width: 136,
      render: (_, item) => (
        <div className="gl-tabular" style={{ fontSize: 12 }}>
          <div>
            <Typography.Text type="secondary">换 </Typography.Text>
            <span>{formatRatioPct(item.turnover)}</span>
          </div>
          <div>
            <Typography.Text type="secondary">PE/PB </Typography.Text>
            <span>
              {item.pe_ttm != null ? Number(item.pe_ttm).toFixed(1) : "—"} /{" "}
              {item.pb != null ? Number(item.pb).toFixed(2) : "—"}
            </span>
          </div>
        </div>
      ),
    },
    {
      title: "自定义分组",
      key: "groups",
      width: 165,
      render: (_, item) => (
        <div className="gl-chip-list">
          {item.group_ids.length > 0 ? (
            item.group_ids.map((gid) => {
              const g = groupMap[gid];
              return g ? (
                <Tag key={gid} color="geekblue" style={{ marginInlineEnd: 0 }}>
                  {g.name}
                </Tag>
              ) : null;
            })
          ) : (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              未分组
            </Typography.Text>
          )}
        </div>
      ),
    },
    {
      title: "备注",
      dataIndex: "note",
      width: 130,
      render: (_, item) =>
        item.note ? (
          <Typography.Text
            ellipsis={{ tooltip: item.note }}
            style={{ maxWidth: 120 }}
          >
            {item.note}
          </Typography.Text>
        ) : (
          <Typography.Text type="secondary">—</Typography.Text>
        ),
    },
    {
      title: "操作",
      key: "actions",
      fixed: "right",
      width: 290,
      align: "right",
      render: (_, item) => (
        <Space size={4} wrap>
          <Button
            type="link"
            size="small"
            icon={<FundOutlined />}
            onClick={() =>
              onOpenStock({
                symbol: item.symbol,
                name: item.name || null,
                currency: item.currency,
                day: item.latest_day,
              })
            }
          >
            总览
          </Button>
          <Button
            type="link"
            size="small"
            disabled={collectStock.isPending}
            onClick={() => {
              setSelection(null);
              setForceRefresh(false);
              setSyncItem(item);
            }}
          >
            同步数据
          </Button>
          <Button
            type="link"
            size="small"
            icon={<EditOutlined />}
            onClick={() => openEditDrawer(item)}
          >
            分组
          </Button>
          <Popconfirm
            title={`确认将 ${item.name || item.symbol} 移出自选？`}
            description="将停止自选自动采集，保留历史数据、备注和分组。可在「已归档」中恢复。"
            okText="确认移出"
            cancelText="取消"
            onConfirm={() => removeItemMutation.mutate(item.symbol)}
          >
            <Button type="link" size="small" danger icon={<DeleteOutlined />}>
              移出
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <PageContainer
      title="我的自选"
      subTitle={archived ? "仅展示本地记录，恢复自选后重新纳入自动采集。" : "缺少价格时自动向腾讯获取行情，每 15 秒更新本地列表。点击股票名称查看总览。"}
      extra={archived ? [] : [
        <Composite key="composite" symbols={items.map(x=>x.symbol)} />,
        <Button
          key="sync-quotes"
          icon={<SyncOutlined spin={syncing} />}
          loading={syncing}
          disabled={items.length === 0}
          onClick={() => refreshQuotesMutation.mutate(undefined)}
        >
          {quoteTask ? (quoteProgress.data?.state === "running"
            ? `同步行情 ${quoteProgress.data.progress}%` : "行情排队中") : "同步最新行情"}
        </Button>,
        <Button
          key="new-group"
          icon={<FolderAddOutlined />}
          onClick={() => openGroupDrawer()}
        >
          新建分组
        </Button>,
        <Button
          key="add-stock"
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => {
            if (typeof selectedGroup === "number") {
              setAddGroupIds([selectedGroup]);
            } else {
              setAddGroupIds([]);
            }
            setAddOpen(true);
          }}
        >
          添加自选股
        </Button>,
      ]}
    >
      <Tabs
        activeKey={archived ? "archived" : "current"}
        onChange={(key) => setArchived(key === "archived")}
        items={[{ key: "current", label: "当前自选" }, { key: "archived", label: "已归档" }]}
      />
      {archived ? (
        archive.isError ? (
          <Alert type="error" message="归档读取失败" action={
            <Button onClick={() => void archive.refetch()}>重试</Button>
          } />
        ) : (
          <ProTable<ArchivedStock>
            key="archive"
            rowKey="symbol"
            search={false}
            options={false}
            loading={archive.isLoading}
            dataSource={archive.data ?? []}
            scroll={{ x: "max-content" }}
            locale={{ emptyText: "暂无已归档的股票" }}
            columns={[
              { title: "股票", render: (_, row) => (
                <Button type="link" onClick={() => onOpenStock({ ...row, day: row.latest_day })}>
                  {row.name} {row.symbol}
                </Button>
              ) },
              { title: "分组", render: (_, row) => row.groups.join("、") || "—" },
              { title: "备注", dataIndex: "note", width: 220, ellipsis: true },
              { title: "加入时间", dataIndex: "added_at", valueType: "dateTime" },
              { title: "移出时间", dataIndex: "archived_at", valueType: "dateTime" },
              { title: "日线截至", dataIndex: "latest_day" },
              { title: "操作", fixed: "right", render: (_, row) => (
                <Space>
                  <Button type="link" onClick={() => onOpenStock({ ...row, day: row.latest_day })}>总览</Button>
                  <Button loading={restore.isPending && restore.variables === row.symbol}
                    onClick={() => restore.mutate(row.symbol)}>恢复自选</Button>
                  <Button danger type="link" disabled={restore.isPending}
                    onClick={() => setPurgeTarget(row)}>彻底删除</Button>
                </Space>
              ) },
            ]}
          />
        )
      ) : <>
      <ProCard bordered style={{ marginBottom: 14 }} bodyStyle={{ padding: "12px 16px" }}>
        <div className="gl-watchlist-groups-bar">
          <div className="gl-chip-list">
            <Button
              size="small"
              type={selectedGroup === "all" ? "primary" : "default"}
              icon={<StarFilled />}
              onClick={() => setSelectedGroup("all")}
            >
              全部自选 ({items.length})
            </Button>
            <Button
              size="small"
              type={selectedGroup === "ungrouped" ? "primary" : "default"}
              onClick={() => setSelectedGroup("ungrouped")}
            >
              未分组 ({ungroupedCount})
            </Button>
            {groups.map((g) => (
              <Space.Compact key={g.id} size="small" className="gl-group-chip">
                <Button
                  type={selectedGroup === g.id ? "primary" : "default"}
                  icon={<FolderOutlined />}
                  onClick={() => {
                    setMenuGroup(null);
                    setSelectedGroup(g.id);
                  }}
                  onContextMenu={(event) => {
                    event.preventDefault();
                    setMenuGroup(g.id);
                  }}
                >
                  {g.name} ({g.count})
                </Button>
                <Dropdown
                  trigger={["click"]}
                  autoFocus
                  open={menuGroup === g.id}
                  onOpenChange={(open) => setMenuGroup(open ? g.id : null)}
                  menu={{
                    items: [
                      { key: "rename", icon: <EditOutlined />, label: "重命名" },
                      { type: "divider" },
                      { key: "delete", icon: <DeleteOutlined />, label: "删除分组", danger: true },
                    ],
                    onClick: ({ key }) => {
                      setMenuGroup(null);
                      if (key === "rename") openGroupDrawer(g);
                      if (key === "delete") {
                        modal.confirm({
                          title: "确认删除分组？",
                          content: (
                            <>
                              <p>「{g.name}」包含 {g.count} 只股票。</p>
                              股票仍保留在「全部自选」中，其他分组和历史数据不受影响。
                            </>
                          ),
                          autoFocusButton: "cancel",
                          cancelText: "取消",
                          okText: "确认删除",
                          okButtonProps: { danger: true },
                          onOk: () => deleteGroupMutation.mutateAsync(g.id),
                        });
                      }
                    },
                  }}
                >
                  <Button
                    className="gl-group-more"
                    type={selectedGroup === g.id ? "primary" : "default"}
                    aria-label={g.name + "更多操作"}
                    aria-haspopup="menu"
                    aria-expanded={menuGroup === g.id}
                    icon={<EllipsisOutlined />}
                    onContextMenu={(event) => {
                      event.preventDefault();
                      setMenuGroup(g.id);
                    }}
                  />
                </Dropdown>
              </Space.Compact>
            ))}
          </div>
          {data?.refreshed_at && (
            <Typography.Text
              type="secondary"
              className="gl-tabular"
              style={{ fontSize: 12 }}
            >
              刷新于{" "}
              {new Date(data.refreshed_at).toLocaleTimeString([], {
                hour: "2-digit",
                minute: "2-digit",
                second: "2-digit",
              })}
            </Typography.Text>
          )}
        </div>
      </ProCard>

      <ProTable<WatchlistRow>
        headerTitle={
          selectedGroup === "all"
            ? "自选行情列表"
            : selectedGroup === "ungrouped"
              ? "未分组自选股"
              : `分组 · ${groupMap[selectedGroup]?.name ?? ""}`
        }
        rowKey="symbol"
        search={false}
        loading={isFetching && !data}
        dataSource={filteredItems}
        columns={columns}
        scroll={{ x: "max-content" }}
        pagination={
          filteredItems.length > 20
            ? { pageSize: 20, showSizeChanger: true }
            : false
        }
        toolBarRender={() => [
          <Input
            key="search"
            allowClear
            size="small"
            prefix={<SearchOutlined />}
            placeholder="筛选代码 / 名称 / 备注"
            aria-label="筛选自选股"
            style={{ width: 200 }}
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
          />,
          <Select
            key="market"
            size="small"
            aria-label="按市场筛选"
            style={{ width: 110 }}
            value={marketFilter}
            onChange={setMarketFilter}
            options={[
              { label: "全部市场", value: "all" },
              { label: "沪市 SH", value: "SH" },
              { label: "深市 SZ", value: "SZ" },
              { label: "北交 BJ", value: "BJ" },
              { label: "港股 HK", value: "HK" },
            ]}
          />,
        ]}
        options={{
          reload: () => void refetch(),
          density: true,
          setting: true,
        }}
        locale={{
          emptyText: (
            <Empty
              description={
                items.length === 0
                  ? isError ? "自选列表读取失败，请刷新重试" : "还没有自选股，添加后将自动加入数据获取范围"
                  : "当前筛选条件下暂无股票"
              }
            >
              {items.length === 0 && (
                <Button
                  type="primary"
                  icon={<PlusOutlined />}
                  onClick={() => setAddOpen(true)}
                >
                  添加第一只自选股
                </Button>
              )}
            </Empty>
          ),
        }}
      />

      </>}

      {/* 添加自选股右侧抽屉 */}
      <Drawer
        title="添加自选股"
        open={addOpen}
        width="min(520px, 100vw)"
        destroyOnHidden
        onClose={() => setAddOpen(false)}
        footer={
          <Space style={{ display: "flex", justifyContent: "flex-end" }}>
            <Button onClick={() => setAddOpen(false)}>取消</Button>
            <Button
              type="primary"
              loading={addMutation.isPending}
              disabled={!parsedSymbols.length || Boolean(invalidSymbol)}
              onClick={() =>
                addMutation.mutate({
                  symbols: parsedSymbols,
                  group_ids: addGroupIds,
                  note: addNote,
                })
              }
            >
              加入自选并纳入采集 ({parsedSymbols.length})
            </Button>
          </Space>
        }
      >
        <Form layout="vertical">
          <Form.Item
            label="从本地已采集名录快速查找"
            extra="同步证券名录后可按名称或代码搜索。只有日线记录时可按代码搜索。"
          >
            <Input
              allowClear
              prefix={<SearchOutlined />}
              placeholder="输入股票名称或代码片段，如 茅台 / 00700"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
            />
            {searchText.trim().length > 0 && (
              <div className="gl-search-suggestions">
                {suggestions && suggestions.length > 0 ? (
                  <div className="gl-chip-list">
                    {suggestions.map((s) => (
                      <Tag
                        key={s.symbol}
                        color={s.in_watchlist ? "default" : "processing"}
                        style={{ cursor: "pointer", marginInlineEnd: 0 }}
                        onClick={() => appendSuggestionSymbol(s.symbol)}
                      >
                        + {s.symbol} {s.name}
                        {s.in_watchlist ? "（已在自选）" : ""}
                      </Tag>
                    ))}
                  </div>
                ) : (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    本地名录暂无匹配，可直接下方输入带市场前缀的代码添加。
                  </Typography.Text>
                )}
              </div>
            )}
          </Form.Item>

          <Form.Item
            label="股票代码（支持批量粘贴）"
            required
            validateStatus={invalidSymbol ? "error" : undefined}
            help={
              invalidSymbol
                ? `代码格式无效：${invalidSymbol}（须带市场前缀，如 SH.600519、SZ.300750、BJ.920001、HK.00700）`
                : "支持逗号、空格或换行分隔；沪深京为 6 位数字，港股为 5 位数字。"
            }
          >
            <Input.TextArea
              aria-label="自选股票代码"
              rows={3}
              placeholder="例如：SH.600519, SZ.300750, HK.00700"
              value={addInput}
              onChange={(e) => setAddInput(e.target.value)}
            />
          </Form.Item>

          <Form.Item label="加入自定义分组（可多选）">
            <Select
              mode="multiple"
              allowClear
              aria-label="加入自定义分组"
              placeholder="留空则仅归入「全部自选」"
              value={addGroupIds}
              onChange={setAddGroupIds}
              options={groups.map((g) => ({ label: g.name, value: g.id }))}
            />
          </Form.Item>

          <Form.Item label="研究备注">
            <Input.TextArea
              rows={2}
              maxLength={256}
              placeholder="可选，记录关注逻辑、观察催化剂或买点条件"
              value={addNote}
              onChange={(e) => setAddNote(e.target.value)}
            />
          </Form.Item>
        </Form>
      </Drawer>

      {/* 编辑个股分组与备注右侧抽屉 */}
      <Drawer
        title={
          editingItem
            ? `分组与备注 · ${editingItem.name || editingItem.symbol}`
            : "分组与备注"
        }
        open={Boolean(editingItem)}
        width="min(460px, 100vw)"
        destroyOnHidden
        onClose={() => setEditingItem(null)}
        footer={
          <Space style={{ display: "flex", justifyContent: "flex-end" }}>
            <Button onClick={() => setEditingItem(null)}>取消</Button>
            <Button
              type="primary"
              loading={updateItemMutation.isPending}
              onClick={() => {
                if (!editingItem) return;
                updateItemMutation.mutate({
                  symbol: editingItem.symbol,
                  payload: {
                    name: editName,
                    group_ids: editGroupIds,
                    note: editNote,
                  },
                });
              }}
            >
              保存
            </Button>
          </Space>
        }
      >
        {editingItem && (
          <Form layout="vertical">
            <Form.Item label="证券代码">
              <Input value={editingItem.symbol} disabled />
            </Form.Item>
            <Form.Item
              label="个人别名"
              extra="留空时使用证券主表名称，未同步名录时显示代码。"
            >
              <Input
                maxLength={64}
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
                placeholder="例如 贵州茅台"
              />
            </Form.Item>
            <Form.Item label="所属自定义分组（可多选）">
              <Select
                mode="multiple"
                allowClear
                aria-label="编辑所属分组"
                placeholder="选择分组"
                value={editGroupIds}
                onChange={setEditGroupIds}
                options={groups.map((g) => ({ label: g.name, value: g.id }))}
              />
            </Form.Item>
            <Form.Item label="研究备注">
              <Input.TextArea
                rows={3}
                maxLength={256}
                value={editNote}
                onChange={(e) => setEditNote(e.target.value)}
                placeholder="记录关注原因或跟踪要点"
              />
            </Form.Item>
          </Form>
        )}
      </Drawer>

      {/* 新建 / 重命名自定义分组右侧抽屉 */}
      <Drawer
        title={editingGroup ? "重命名自定义分组" : "新建自定义分组"}
        open={groupDrawerOpen}
        width="min(420px, 100vw)"
        destroyOnHidden
        onClose={() => setGroupDrawerOpen(false)}
        footer={
          <Space style={{ display: "flex", justifyContent: "flex-end" }}>
            <Button onClick={() => setGroupDrawerOpen(false)}>取消</Button>
            <Button
              type="primary"
              loading={saveGroupMutation.isPending}
              disabled={!groupName.trim()}
              onClick={() =>
                saveGroupMutation.mutate({
                  id: editingGroup?.id,
                  name: groupName.trim(),
                })
              }
            >
              保存分组
            </Button>
          </Space>
        }
      >
        <Form layout="vertical">
          <Form.Item label="分组名称" required>
            <Input
              aria-label="自定义分组名称"
              maxLength={48}
              value={groupName}
              onChange={(e) => setGroupName(e.target.value)}
              placeholder="例如：高股息、核心科技、AI 算力、港股观察"
              onPressEnter={() => {
                if (groupName.trim()) {
                  saveGroupMutation.mutate({
                    id: editingGroup?.id,
                    name: groupName.trim(),
                  });
                }
              }}
            />
          </Form.Item>
        </Form>
      </Drawer>
      <Modal
        title={`彻底删除 ${purgeTarget?.name ?? ""} ${purgeTarget?.symbol ?? ""}？`}
        open={Boolean(purgeTarget)}
        cancelText="取消"
        okText="确认彻底删除"
        okButtonProps={{ danger: true }}
        confirmLoading={purge.isPending}
        onCancel={() => !purge.isPending && setPurgeTarget(null)}
        onOk={() => purgeTarget && purge.mutate(purgeTarget)}
      >
        <Alert type="warning" showIcon message="此操作无法撤销"
          description="将清除归档、备注、个人分组和专属采集数据。已纳入全市场计划的共享行情、股本、估值、财务指标和资金数据会保留。" />
      </Modal>
      <Modal
        title={`同步数据 · ${syncItem?.name ?? ""} ${syncItem?.symbol ?? ""}`}
        open={Boolean(syncItem)}
        okText={forceRefresh ? "开始强制刷新" : "开始同步"}
        cancelText="取消"
        confirmLoading={collectStock.isPending}
        okButtonProps={{ disabled: !selected.length }}
        onCancel={() => !collectStock.isPending && setSyncItem(null)}
        onOk={() => syncItem && collectStock.mutate({ symbol: syncItem.symbol, groups: selected, force: forceRefresh })}
      >
        <Typography.Paragraph type="secondary">
          仅同步已保存计划中适用于该股的项目。沿用各项来源、年限、限速和重试设置，重复项目只执行一次。
        </Typography.Paragraph>
        {options.length ? (
          <Space direction="vertical" size="middle">
            <Checkbox
              checked={codes.length > 0 && selected.length === codes.length}
              indeterminate={selected.length > 0 && selected.length < codes.length}
              disabled={!codes.length || collectStock.isPending}
              onChange={(e) => setSelection(e.target.checked ? null : [])}
            >
              全选（{selected.length}/{codes.length}）
            </Checkbox>
            <Checkbox.Group
              style={{ display: "grid", gridTemplateColumns: "repeat(2, 1fr)", gap: 12 }}
              options={options}
              value={selected}
              disabled={collectStock.isPending}
              onChange={setSelection}
            />
            <Typography.Text type="secondary">
              本次同步 {syncDatasets.length} 项{syncDatasets.length ? " · " + syncDatasets.map(datasetLabel).join("、") : ""}
            </Typography.Text>
            {preview.data?.filter(plan => selected.includes(plan.code)).map(plan => {
              const policies = new Map<string,string[]>();
              for (const item of plan.items) {
                const source = item.source === "auto" ? "自动择源" : providerName(item.source);
                const key = `${source} · ${item.years} 年 · 每分钟 ${item.rate} 次 · 重试 ${item.retries} 次`;
                policies.set(key, [...(policies.get(key) ?? []),datasetLabel(item.dataset)]);
              }
              return Array.from(policies, ([key, datasets]) => (
                <Typography.Text type="secondary" key={plan.code + key} style={{ display: "block" }}>
                  {plan.name} · {key} · {datasets.join("、")}
                </Typography.Text>
              ));
            })}
            <Checkbox checked={forceRefresh} disabled={collectStock.isPending}
              onChange={e => setForceRefresh(e.target.checked)}>
              强制刷新所选项目
            </Checkbox>
            {forceRefresh && <Typography.Text type="warning">
              将重新请求所选项目的可用历史，所选技术指标会重新计算，耗时可能较长。
            </Typography.Text>}
          </Space>
        ) : preview.isError ? (
          <Button onClick={() => void preview.refetch()}>计划加载失败，点击重试</Button>
        ) : preview.isPending ? "正在加载计划…" : "暂无可同步的计划"}
      </Modal>
    </PageContainer>
  );
}
