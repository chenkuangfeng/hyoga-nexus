import { useMemo, useState } from "react";
import {
  App,
  Button,
  Drawer,
  Empty,
  Form,
  Input,
  Popconfirm,
  Select,
  Space,
  Statistic,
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
  PlusOutlined,
  ScheduleOutlined,
  SearchOutlined,
  StarFilled,
} from "@ant-design/icons";
import {
  PageContainer,
  ProCard,
  ProTable,
  type ProColumns,
} from "@ant-design/pro-components";
import { useMutation, useQuery } from "@tanstack/react-query";
import { queryClient, request } from "../api";
import { formatPrice } from "../Market";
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
}

/**
 * 「我的分析 · 我的自选」主页面。
 * 统一维护自选股与多对多自定义分组；全部自选股自动作为个股类计划任务的采集范围，
 * 点击任意自选股即可打开基于已入库多维数据的个股综合总览页。
 */
export function WatchlistPage({
  colorScheme,
  onOpenStock,
  onGoToSchedules,
  onWatchlistMutated,
}: WatchlistPageProps) {
  const { message } = App.useApp();
  const [selectedGroup, setSelectedGroup] = useState<number | "all" | "ungrouped">("all");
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

  const { data, isFetching, refetch } = useQuery<WatchlistResponse | null>({
    queryKey: ["watchlist"],
    queryFn: () => request<WatchlistResponse>("watchlist"),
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
    void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
    void queryClient.invalidateQueries({ queryKey: ["market"] });
    void queryClient.invalidateQueries({ queryKey: ["stock-overview"] });
    onWatchlistMutated();
  };

  const addMutation = useMutation({
    mutationFn: (payload: {
      symbols: string[];
      group_ids: number[];
      note: string;
    }) => request<{ added: number; total: number }>("watchlist/items", "POST", payload),
    onSuccess: (res) => {
      message.success(
        res ? `已加入自选（新增 ${res.added} 只，共处理 ${res.total} 只）` : "已加入自选",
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
    }) => request(`watchlist/items/${encodeURIComponent(symbol)}`, "PATCH", payload),
    onSuccess: () => {
      message.success("已更新自选配置");
      setEditingItem(null);
      invalidate();
    },
    onError: (e: Error) => message.error(e.message),
  });

  const removeItemMutation = useMutation({
    mutationFn: (symbol: string) =>
      request(`watchlist/items/${encodeURIComponent(symbol)}`, "DELETE"),
    onSuccess: () => {
      message.success("已移出自选");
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
  const groupMap = useMemo(
    () => Object.fromEntries(groups.map((g) => [g.id, g])) as Record<number, WatchlistGroup>,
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
      if (selectedGroup === "ungrouped" && item.group_ids.length > 0) return false;
      if (typeof selectedGroup === "number" && !item.group_ids.includes(selectedGroup)) {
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
    });
  }, [items, selectedGroup, marketFilter, keyword]);

  const syncedCount = useMemo(
    () => items.filter((i) => i.bars > 0 || Object.keys(i.datasets).length > 0).length,
    [items],
  );

  const upColor = colorScheme === "cn" ? "#cf1322" : "#13855f";
  const downColor = colorScheme === "cn" ? "#13855f" : "#cf1322";

  const openEditDrawer = (item: WatchlistItem) => {
    setEditingItem(item);
    setEditName(item.name);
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

  const columns: ProColumns<WatchlistItem>[] = [
    {
      title: "股票",
      key: "stock",
      width: 200,
      render: (_, item) => {
        const mk = MARKET_META[item.market] ?? { label: item.market, color: "default" };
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
            </Space>
            <div style={{ marginTop: 2 }}>
              <Typography.Text type="secondary" className="gl-tabular" style={{ fontSize: 12 }}>
                {item.symbol}
              </Typography.Text>
            </div>
          </div>
        );
      },
    },
    {
      title: "自定义分组",
      key: "groups",
      width: 190,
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
      title: "最新价 / 涨跌",
      key: "price",
      align: "right",
      width: 150,
      render: (_, item) => {
        const pct = item.change_pct;
        const pctColor =
          pct == null ? undefined : pct > 0 ? upColor : pct < 0 ? downColor : undefined;
        return (
          <div className="gl-tabular">
            <Typography.Text strong>
              {formatPrice(item.latest_close, item.currency)}
            </Typography.Text>
            {pct != null && (
              <span
                style={{
                  marginLeft: 6,
                  fontSize: 12,
                  fontWeight: 600,
                  color: pctColor,
                }}
              >
                {pct > 0 ? "+" : ""}
                {pct.toFixed(2)}%
              </span>
            )}
            <div>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {item.latest_day || "待采集"}
              </Typography.Text>
            </div>
          </div>
        );
      },
    },
    {
      title: "已抓取数据",
      key: "datasets",
      width: 230,
      render: (_, item) => {
        const entries = Object.entries(item.datasets);
        if (!entries.length) {
          return (
            <Tag color="default">等待计划任务抓取</Tag>
          );
        }
        return (
          <div className="gl-chip-list">
            {entries.slice(0, 4).map(([ds, count]) => (
              <Tag key={ds} color={ds === "日线" ? "processing" : "default"} style={{ marginInlineEnd: 0 }}>
                {ds} {count}
              </Tag>
            ))}
            {entries.length > 4 && (
              <Tooltip title={entries.map(([d, c]) => `${d} (${c})`).join("、")}>
                <Tag style={{ marginInlineEnd: 0 }}>+{entries.length - 4}</Tag>
              </Tooltip>
            )}
          </div>
        );
      },
    },
    {
      title: "备注",
      dataIndex: "note",
      width: 160,
      render: (_, item) =>
        item.note ? (
          <Typography.Text ellipsis={{ tooltip: item.note }} style={{ maxWidth: 150 }}>
            {item.note}
          </Typography.Text>
        ) : (
          <Typography.Text type="secondary">—</Typography.Text>
        ),
    },
    {
      title: "操作",
      key: "actions",
      width: 195,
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
            icon={<EditOutlined />}
            onClick={() => openEditDrawer(item)}
          >
            分组
          </Button>
          <Popconfirm
            title={`确认将 ${item.name || item.symbol} 移出自选？`}
            description="移出后该股票将不再随计划任务自动抓取，已入库的历史数据会继续保留。"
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
      subTitle="统一管理关注的沪深京港股票与自定义分组；自选中的全部股票会自动纳入计划任务的数据获取范围，点击股票查看基于已抓取数据的综合情况。"
      extra={[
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
      <div className="gl-stats-grid">
        <ProCard bordered>
          <Statistic
            title="自选股票"
            value={items.length}
            suffix="只"
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
          <div style={{ marginTop: 6 }}>
            {(data?.markets ?? []).length > 0 ? (
              <Space size={4} wrap>
                {(data?.markets ?? []).map((m) => (
                  <Tag key={m} color={MARKET_META[m]?.color}>
                    {MARKET_META[m]?.label ?? m}
                  </Tag>
                ))}
              </Space>
            ) : (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                尚未添加标的
              </Typography.Text>
            )}
          </div>
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="自定义分组"
            value={groups.length}
            suffix="个"
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            未分组 {ungroupedCount} 只
          </Typography.Text>
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="已有抓取数据"
            value={syncedCount}
            suffix={`/ ${items.length}`}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            点开个股可看多维总览
          </Typography.Text>
        </ProCard>
        <ProCard bordered>
          <div className="gl-auto-sync-card">
            <div>
              <Typography.Text type="secondary" style={{ fontSize: 13 }}>
                数据采集联动
              </Typography.Text>
              <div style={{ marginTop: 6 }}>
                <Tag color="success">全部自选自动纳入采集</Tag>
              </div>
            </div>
            <Button
              size="small"
              icon={<ScheduleOutlined />}
              onClick={onGoToSchedules}
            >
              计划任务
            </Button>
          </div>
        </ProCard>
      </div>

      <ProCard bordered style={{ marginBottom: 16 }}>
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
              <Space.Compact key={g.id} size="small">
                <Button
                  type={selectedGroup === g.id ? "primary" : "default"}
                  icon={<FolderOutlined />}
                  onClick={() => setSelectedGroup(g.id)}
                >
                  {g.name} ({g.count})
                </Button>
                <Tooltip title={`重命名分组「${g.name}」`}>
                  <Button
                    aria-label={`重命名分组 ${g.name}`}
                    icon={<EditOutlined />}
                    onClick={() => openGroupDrawer(g)}
                  />
                </Tooltip>
                <Popconfirm
                  title={`删除分组「${g.name}」？`}
                  description="不会删除分组中的自选股，股票仍保留在「全部自选」。"
                  okText="删除"
                  cancelText="取消"
                  onConfirm={() => deleteGroupMutation.mutate(g.id)}
                >
                  <Button
                    aria-label={`删除分组 ${g.name}`}
                    danger
                    icon={<DeleteOutlined />}
                  />
                </Popconfirm>
              </Space.Compact>
            ))}
          </div>
        </div>
      </ProCard>

      <ProTable<WatchlistItem>
        headerTitle={
          selectedGroup === "all"
            ? "全部自选股"
            : selectedGroup === "ungrouped"
              ? "未分组自选股"
              : `分组 · ${groupMap[selectedGroup]?.name ?? ""}`
        }
        rowKey="symbol"
        search={false}
        loading={isFetching}
        dataSource={filteredItems}
        columns={columns}
        scroll={{ x: 960 }}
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
                  ? "还没有自选股，添加后将自动加入数据获取范围"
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
            extra="若已同步过「基础与市场 → 证券」名录或日线，可按名称/代码点选。"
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
            <Form.Item label="显示名称" extra="留空时自动使用已抓取的行情或名录名称。">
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
    </PageContainer>
  );
}
