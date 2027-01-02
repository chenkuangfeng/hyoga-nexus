import { PageFrame } from "./features/shared/PageFrame";
import {modules} from "./features/quant/modules";
import {QuantPage} from "./features/quant/QuantPage";
import {Overview} from "./features/overview/Overview";
import {Picks} from "./features/picks/Picks";
import {Smart} from "./features/selection/Smart";

import { GlobalSettingsPage } from "./pages/GlobalSettingsPage";
import {origins} from "./features/stock/origin";
import { ResearchPage } from "./features/dragon/ResearchPage";
import { ProfilesPage } from "./features/dragon/Dashboard";
import { ReviewPage } from "./review/ReviewPage";
import { SentimentPage } from "./pages/SentimentPage";
import { StocksPage } from "./pages/StocksPage";
import { MonitorPage } from "./pages/DataCenter";
import { ScreenerPage } from "./screening/ScreenerPage";
import {DatasetsPage} from "./pages/DatasetsPage";
import { createRoot } from "react-dom/client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { App, Badge, Button, ConfigProvider, Space, Spin, Tooltip } from "antd";
import zhCN from "antd/locale/zh_CN";
import {
  DashboardOutlined,
  BgColorsOutlined,
  DatabaseOutlined,
  FundOutlined,
  FilterOutlined,
  HistoryOutlined,
  KeyOutlined,
  LogoutOutlined,
  MoonOutlined,
  SafetyCertificateOutlined,
  ScheduleOutlined,
  SettingOutlined,
  StarOutlined,
  SunOutlined,
} from "@ant-design/icons";
import { ProConfigProvider, ProLayout } from "@ant-design/pro-components";
import {
  QueryClientProvider,
  useMutation,
  useQuery,
} from "@tanstack/react-query";
import "./style.css";
import { queryClient, request } from "./api";
import { Brand, BrandLogo } from "./components/Brand";
import { ThemeDrawer } from "./components/ThemeDrawer";
import { WorkspaceTabs } from "./components/WorkspaceTabs";
import { JobsPage } from "./pages/JobsPage";
import { LoginPage } from "./pages/LoginPage";
import { SecurityPage } from "./pages/SecurityPage";
import { StockOverviewPage } from "./pages/StockOverviewPage";
import { WatchlistPage } from "./pages/WatchlistPage";
import {
  DEFAULT_THEME_SETTINGS,
  buildAntdTheme,
  buildProLayoutToken,
  loadThemeSettings,
  saveThemeSettings,
  useSystemDark,
} from "./theme";
import type {
  StaticTabKey,
  TabKey,
  ThemeSettings,
  WorkspaceData,
  WorkspaceTab,
} from "./types";

interface MenuLeafDef {
  key: StaticTabKey;
  title: string;
  icon: JSX.Element;
}

interface MenuGroupDef {
  path: string;
  name: string;
  icon: JSX.Element;
  children: MenuLeafDef[];
}

/** 菜单只列业务入口，专题和旧链接保留可恢复页签。 */
const MENU_GROUPS:MenuGroupDef[]=[
 {path:"/analysis",name:"工作台",icon:<DashboardOutlined/>,children:[
 {key:"/overview",title:"市场总览",icon:<DashboardOutlined/>},
 {key:"/watchlist",title:"我的自选",icon:<StarOutlined/>},
 {key:"/picks",title:"每日精选",icon:<FundOutlined/>},
 {key:"/selection",title:"智能选股",icon:<FilterOutlined/>}]},
 {path:"/radar",name:"龙虎榜研究",icon:<FundOutlined/>,children:[
 {key:"/dragon/overview",title:"龙虎榜总览",icon:<FundOutlined/>},
 {key:"/hot-money/profiles",title:"席位分析",icon:<FundOutlined/>},
 {key:"/dragon/tracking",title:"龙虎榜跟踪",icon:<FundOutlined/>}]},
 {path:"/lab",name:"量化研究",icon:<FundOutlined/>,children:Object.entries(modules).map(([key,title])=>({key:key==="home"?"/quant":`/quant/${key}` as const,title,icon:<FundOutlined/>}))},
  {
    path: "/collection",
    name: "采集管理",
    icon: <ScheduleOutlined />,
    children: [
      { key: "/jobs", title: "计划任务", icon: <ScheduleOutlined /> },
      { key: "/global-settings", title: "全局配置", icon: <SettingOutlined /> },
      { key: "/tasks", title: "任务中心", icon: <HistoryOutlined /> },
    ],
  },
  {
    path: "/data",
    name: "数据中心",
    icon: <DatabaseOutlined />,
    children: [
      { key: "/stocks", title: "股票信息", icon: <FundOutlined /> },
      { key: "/monitor", title: "数据监控", icon: <DashboardOutlined /> },
      { key: "/datasets", title: "数据浏览", icon: <DatabaseOutlined /> },
    ],
  },
  {
    path: "/system",
    name: "系统与安全",
    icon: <SafetyCertificateOutlined />,
    children: [
      { key: "/security", title: "凭据与审计", icon: <KeyOutlined /> },
    ],
  },
];

const STATIC_MENUS: MenuLeafDef[] = [...MENU_GROUPS.flatMap((g) => g.children),
 {key:"/sentiment",title:"市场情绪",icon:<FundOutlined/>},{key:"/reviews",title:"盘后复盘",icon:<HistoryOutlined/>},{key:"/screening",title:"策略筛选",icon:<FilterOutlined/>}];

/** 稳定引用的 ProLayout 路由树，避免重渲染时触发内部菜单状态重置。 */
const PRO_LAYOUT_ROUTE = {
  path: "/",
  routes: MENU_GROUPS.map((group) => ({
    path: group.path,
    name: group.name,
    icon: group.icon,
    routes: group.children.map((child) => ({
      path: child.key,
      name: child.title,
      icon: child.icon,
    })),
  })),
};

const DEFAULT_OPEN_KEYS: string[] = [];

const HOME_TAB: WorkspaceTab = {
  key: "/overview",
  title: "市场总览",
  kind: "static",
};

const TABS_STORAGE_KEY = "guanlan:open-tabs:v1";

function dragonTabFromHash() {
  const route = window.location.hash;
  return route === "#/dragon/picks" ? "picks" : route === "#/dragon/review" ? "review" : "tracking";
}

function parseHashKey(): TabKey | null {
  if (typeof window === "undefined") return null;
  const raw = decodeURIComponent(window.location.hash.replace(/^#/, ""));
  if(["/dragon","/hot-money","/dragon/daily"].includes(raw))return "/dragon/overview";
  if (["/dragon/picks", "/dragon/review"].includes(raw)) return "/dragon/tracking";
  if(raw==="/market"||raw==="/analysis")return HOME_TAB.key;
  const leaf=STATIC_MENUS.find(m=>m.key===raw)
  if(leaf)return leaf.key
  if (/^\/market\/[A-Z]{2}\.[A-Z0-9]+$/.test(raw)) {
    return raw as TabKey;
  }
  return null;
}

function loadInitialTabs(): { tabs: WorkspaceTab[]; activeKey: TabKey } {
  const hashKey = parseHashKey();
  let saved: WorkspaceTab[] = [HOME_TAB];
  if (typeof window !== "undefined") {
    try {
      const raw = window.localStorage.getItem(TABS_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as WorkspaceTab[];
        if (Array.isArray(parsed) && parsed.length > 0) {
          const valid = parsed
            .filter(
              (t) =>
                t &&
                typeof t.key === "string" &&
                typeof t.title === "string" &&
                ((t.kind === "static" && STATIC_MENUS.some((m) => m.key === t.key)) ||
                  (t.kind === "stock" && t.key.startsWith("/market/"))),
            )
            .map((t) => {
              if (t.kind === "static") {
                const def = STATIC_MENUS.find((m) => m.key === t.key);
                return def ? { ...t, title: def.title } : t;
              }
              return t;
            });
          if (valid.length > 0) saved = valid;
        }
      }
    } catch {
      saved = [HOME_TAB];
    }
  }

  if(!saved.some(t=>t.key===HOME_TAB.key))saved.unshift(HOME_TAB);
  if (hashKey && !saved.some((t) => t.key === hashKey)) {
    const staticDef = STATIC_MENUS.find((m) => m.key === hashKey);
    if (staticDef) {
      saved = [
        ...saved,
        { key: staticDef.key, title: staticDef.title, kind: "static" },
      ];
    } else if (hashKey.startsWith("/market/")) {
      const symbol = hashKey.slice("/market/".length);
      saved = [...saved, { key: hashKey, title: symbol, kind: "stock", symbol }];
    }
  }

  const activeKey =
    hashKey && saved.some((t) => t.key === hashKey) ? hashKey : HOME_TAB.key;
  return { tabs: saved, activeKey };
}

/**
 * 个人工作台主界面。
 * 基于 ProComponents ProLayout 标准 Admin 布局，只展示真实清单和持久化任务，不填充演示行情。
 */
function WorkspaceShell({
  themeSettings,
  isDark,
  onPatchTheme,
  onResetTheme,
}: {
  themeSettings: ThemeSettings;
  isDark: boolean;
  onPatchTheme: (patch: Partial<ThemeSettings>) => void;
  onResetTheme: () => void;
}) {
  const initialTabState = useMemo(() => loadInitialTabs(), []);
  const [tabs, setTabs] = useState<WorkspaceTab[]>(initialTabState.tabs);
  const [dragonTab, setDragonTab] = useState(() => dragonTabFromHash());
  const [activeKey, setActiveKey] = useState<TabKey>(initialTabState.activeKey);
  const [openKeys, setOpenKeys] = useState<string[]>(DEFAULT_OPEN_KEYS);
  const [collapsed, setCollapsed] = useState(false);
  const [themeOpen, setThemeOpen] = useState(false);
  const [isDesktop, setIsDesktop] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.innerWidth >= 768 : true,
  );
  const { message } = App.useApp();

  useEffect(() => {
    if (typeof window === "undefined") return;
    const onResize = () => setIsDesktop(window.innerWidth >= 768);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      window.localStorage.setItem(TABS_STORAGE_KEY, JSON.stringify(tabs));
    } catch {
      // 忽略本地存储写入异常
    }
  }, [tabs]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const targetHash = activeKey === "/dragon/tracking" ? "#/dragon/" + dragonTab : `#${activeKey}`;
    if (window.location.hash !== targetHash) {
      window.history.replaceState(null, "", targetHash);
    }
  }, [activeKey, dragonTab]);

  const openStaticTab = useCallback((key: StaticTabKey) => {
    const def = STATIC_MENUS.find((m) => m.key === key);
    if (!def) return;
    setTabs((prev) =>
      prev.some((t) => t.key === key)
        ? prev
        : [...prev, { key: def.key, title: def.title, kind: "static" }],
    );
    setActiveKey(key);
  }, []);

  const openStockTab = useCallback(
    (quote: {
      symbol: string;
      name?: string | null;
      currency?: string | null;
      day?: string | null;
    }) => {
      origins.delete(quote.symbol);
      const key: TabKey = `/market/${quote.symbol}`;
      setTabs((prev) => {
        const nextTab: WorkspaceTab = {
          key,
          title: quote.name ? `${quote.symbol} · ${quote.name}` : quote.symbol,
          kind: "stock",
          symbol: quote.symbol,
          stockName: quote.name,
          currency: quote.currency,
          day: quote.day,
        };
        const idx = prev.findIndex((t) => t.key === key);
        if (idx >= 0) {
          const copy = [...prev];
          copy[idx] = nextTab;
          return copy;
        }
        return [...prev, nextTab];
      });
      setActiveKey(key);
    },
    [],
  );

  const closeTab = useCallback(
    (targetKey: TabKey) => {
      if(targetKey.startsWith("/market/")) origins.delete(targetKey.slice(8));
      setTabs((prev) => {
        const index = prev.findIndex((t) => t.key === targetKey);
        if (index === -1) return prev;
        if (prev.length === 1) {
          if (prev[0].key === HOME_TAB.key) return prev;
          setActiveKey(HOME_TAB.key);
          return [HOME_TAB];
        }
        const next = prev.filter((t) => t.key !== targetKey);
        if (activeKey === targetKey) {
          const fallback = next[Math.min(index, next.length - 1)] ?? HOME_TAB;
          setActiveKey(fallback.key);
        }
        return next;
      });
    },
    [activeKey],
  );

  const closeOtherTabs = useCallback((keepKey: TabKey) => {
    setTabs((prev) => {
      const found = prev.find((t) => t.key === keepKey);
      return found ? [found] : [HOME_TAB];
    });
    setActiveKey(keepKey);
  }, []);

  const closeRightTabs = useCallback(
    (pivotKey: TabKey) => {
      setTabs((prev) => {
        const idx = prev.findIndex((t) => t.key === pivotKey);
        if (idx === -1) return prev;
        const next = prev.slice(0, idx + 1);
        if (!next.some((t) => t.key === activeKey)) {
          setActiveKey(pivotKey);
        }
        return next;
      });
    },
    [activeKey],
  );

  const closeAllTabs = useCallback(() => {
    setTabs([HOME_TAB]);
    setActiveKey(HOME_TAB.key);
  }, []);

  useEffect(() => {
    const onHashChange = () => {
      const hashKey = parseHashKey();
      if (!hashKey) return;
      if (hashKey === "/dragon/tracking") setDragonTab(dragonTabFromHash());
      const staticDef = STATIC_MENUS.find((m) => m.key === hashKey);
      if (staticDef) {
        openStaticTab(staticDef.key);
      } else if (hashKey.startsWith("/market/")) {
        const symbol = hashKey.slice("/market/".length);
        setTabs((prev) =>
          prev.some((t) => t.key === hashKey)
            ? prev
            : [
                ...prev,
                { key: hashKey, title: symbol, kind: "stock", symbol },
              ],
        );
        setActiveKey(hashKey);
      }
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [openStaticTab]);

  const {
    data,
    isPending,
    isFetching,
    isError,
    refetch,
  } = useQuery<WorkspaceData | null>({
    queryKey: ["workspace"],
    queryFn: () => request<WorkspaceData>("workspace"),
    refetchInterval: (q) =>
      activeKey !== "/jobs" && activeKey !== "/tasks" && q.state.data?.jobs.some((j) => ["queued", "running"].includes(j.state))
        ? 1500
        : q.state.data
          ? 30000
          : false,
  });

  const mutation = useMutation({
    mutationFn: ({
      path,
      body,
      method,
    }: {
      path: string;
      body?: unknown;
      method?: string;
    }) => request(path, method || "POST", body),
    onError: (e: Error) => message.error(e.message),
    onSuccess: (_, v) => {
      if (v.path === "logout") {
        origins.clear();
        queryClient.clear();
        try {
          window.localStorage.removeItem(TABS_STORAGE_KEY);
          window.history.replaceState(null, "", window.location.pathname);
        } catch {
          // 忽略本地存储异常
        }
        setTabs([HOME_TAB]);
        setActiveKey(HOME_TAB.key);
        return;
      }
      void queryClient.invalidateQueries({ queryKey: ["market"] });
      void queryClient.invalidateQueries({ queryKey: ["sentiment"] });
      void queryClient.invalidateQueries({ queryKey: ["reviews"] });
      void queryClient.invalidateQueries({ queryKey: ["dragon"] });
      void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      void queryClient.invalidateQueries({ queryKey: ["stocks"] });
      void queryClient.invalidateQueries({ queryKey: ["stock-overview"] });
      void queryClient.invalidateQueries({ queryKey: ["schedule-logs"] });
      void refetch();
    },
  });

  const busy = mutation.isPending;
  const send = useCallback(
    (path: string, body?: unknown, method?: string) =>
      mutation.mutate({ path, body, method }),
    [mutation],
  );

  const toggleDark = useCallback(() => {
    onPatchTheme({ mode: isDark ? "light" : "dark" });
  }, [isDark, onPatchTheme]);

  const refreshAll = useCallback(() => {
    void queryClient.invalidateQueries({queryKey:["workbench"]});
    void queryClient.invalidateQueries({queryKey:["collection","plans"]});
    void refetch();
    void queryClient.invalidateQueries({ queryKey: ["market"] });
    void queryClient.invalidateQueries({ queryKey: ["sentiment"] });
    void queryClient.invalidateQueries({ queryKey: ["reviews"] });
    void queryClient.invalidateQueries({ queryKey: ["dragon"] });
    void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
    void queryClient.invalidateQueries({ queryKey: ["stocks"] });
    void queryClient.invalidateQueries({ queryKey: ["stock-overview"] });
    void queryClient.invalidateQueries({ queryKey: ["schedule-logs"] });
  }, [refetch]);

  if (isPending) {
    return (
      <main className="gl-center">
        <Spin size="large" />
      </main>
    );
  }

  if (isError && !data) {
    return (
      <main className="gl-center">
        <Button onClick={() => void refetch()}>连接失败，重新连接</Button>
      </main>
    );
  }

  if (!data) {
    return (
      <>
        <LoginPage
          busy={busy}
          isDark={isDark}
          themeSettings={themeSettings}
          onToggleDark={toggleDark}
          onOpenTheme={() => setThemeOpen(true)}
          onLogin={(values) => send("login", values)}
        />
        <ThemeDrawer
          open={themeOpen}
          settings={themeSettings}
          isDark={isDark}
          onClose={() => setThemeOpen(false)}
          onChange={onPatchTheme}
          onReset={onResetTheme}
        />
      </>
    );
  }

  const runningJobs = data.jobs.filter((j) =>
    ["queued", "running"].includes(j.state),
  ).length;

  const watchSymbols = data.watchlist_symbols ?? [];
  const activeMenuPath: StaticTabKey = activeKey.startsWith("/market/")
    ? "/watchlist"
    : (activeKey as StaticTabKey);

  const currentTab = tabs.find((t) => t.key === activeKey) ?? HOME_TAB;
  const siderHasDarkBg = isDark || themeSettings.siderTheme === "dark";
  // ProLayout 在 layout="side" 且桌面端（>=768px）时不渲染顶部 GlobalHeader，
  // 此时将主题开关、主题配置与退出登录置于右侧工作区顶栏，确保页面始终仅有一处直观入口。
  const showInlineToolbar = themeSettings.layout === "side" && isDesktop;

  const renderToolbarActions = () => (
    <Space size={4} align="center" className="gl-toolbar-actions">
      {runningJobs > 0 && (
        <Button
          type="text"
          size="small"
          onClick={() => openStaticTab("/tasks")}
        >
          <Badge status="processing" text={`${runningJobs} 项运行中`} />
        </Button>
      )}
      <Tooltip title={isDark ? "切换浅色模式" : "切换深色模式"}>
        <Button
          type="text"
          aria-label="切换明暗主题"
          icon={isDark ? <SunOutlined /> : <MoonOutlined />}
          onClick={toggleDark}
        />
      </Tooltip>
      <Tooltip title="多主题与布局配置">
        <Button
          type="text"
          aria-label="主题配置"
          icon={<BgColorsOutlined />}
          onClick={() => setThemeOpen(true)}
        >
          <span className="gl-hide-xs">主题</span>
        </Button>
      </Tooltip>
      <Button
        type="text"
        icon={<LogoutOutlined />}
        onClick={() => send("logout")}
      >
        退出登录
      </Button>
    </Space>
  );

  return (
    <div className="gl-admin-root">
      <ProLayout
        title="观澜"
        logo={<BrandLogo primaryColor={themeSettings.primaryColor} />}
        layout={themeSettings.layout}
        siderMenuType={themeSettings.siderMenuType}
        menu={{ defaultOpenAll: false, autoClose: false }}
        /* 直接控制 Menu，避免 ProLayout 根据当前地址展开父级。 */
        menuProps={{ openKeys, onOpenChange: setOpenKeys }}
        splitMenus={false}
        navTheme={siderHasDarkBg ? "realDark" : "light"}
        fixSiderbar
        fixedHeader={themeSettings.layout !== "side"}
        siderWidth={224}
        collapsed={collapsed}
        onCollapse={setCollapsed}
        token={buildProLayoutToken(themeSettings, isDark)}
        location={{ pathname: activeMenuPath }}
        route={PRO_LAYOUT_ROUTE}
        headerTitleRender={(_, __, headerProps) => (
          <Brand
            primaryColor={themeSettings.primaryColor}
            collapsed={Boolean(
              headerProps.collapsed &&
                themeSettings.layout === "side" &&
                !headerProps.isMobile,
            )}
            lightText={
              isDark ||
              (themeSettings.siderTheme === "dark" &&
                (themeSettings.layout === "side" ||
                  themeSettings.layout === "top"))
            }
          />
        )}
        menuHeaderRender={(_, __, menuProps) => (
          <Brand
            primaryColor={themeSettings.primaryColor}
            collapsed={Boolean(menuProps?.collapsed && !menuProps?.isMobile)}
            lightText={siderHasDarkBg}
          />
        )}
        menuItemRender={(item, dom) => {
          const isLeaf = STATIC_MENUS.some((m) => m.key === item.path);
          if (!isLeaf) return dom;
          return (
            <a
              href={`#${item.path}`}
              onClick={(e) => {
                e.preventDefault();
                openStaticTab(item.path as StaticTabKey);
              }}
            >
              {dom}
            </a>
          );
        }}
        rightContentRender={
          showInlineToolbar ? false : () => renderToolbarActions()
        }
      >
        {(themeSettings.showTabs || showInlineToolbar) && (
          <div className="gl-workspace-topbar">
            {themeSettings.showTabs ? (
              <div className="gl-workspace-tabs-col">
                <WorkspaceTabs
                  tabs={tabs}
                  activeKey={currentTab.key}
                  counters={{
                    watchlist: watchSymbols.length,
                    jobs: data.jobs.length,
                    runningJobs,
                    credentials: data.credentials.length,
                  }}
                  refreshing={isFetching && activeKey !== "/jobs" && activeKey !== "/tasks"}
                  onSelect={setActiveKey}
                  onClose={closeTab}
                  onCloseOthers={closeOtherTabs}
                  onCloseRight={closeRightTabs}
                  onCloseAll={closeAllTabs}
                  onRefresh={refreshAll}
                />
              </div>
            ) : (
              <div />
            )}
            {showInlineToolbar && (
              <div className="gl-inline-toolbar">{renderToolbarActions()}</div>
            )}
          </div>
        )}

        <div className="gl-page-viewport">
          {currentTab.key === "/watchlist" && (
            <WatchlistPage
              onPurged={(symbol) => closeTab(`/market/${symbol}`)}
              colorScheme={themeSettings.colorScheme}
              onOpenStock={openStockTab}
              onGoToSchedules={() => openStaticTab("/jobs")}
              onWatchlistMutated={() => void refetch()}
            />
          )}

          {tabs.some(t=>t.key==="/overview")&&<div hidden={activeKey!=="/overview"}><Overview active={activeKey==="/overview"}/></div>}
          {activeKey==="/picks"&&<Picks/>}
          {activeKey.startsWith("/dragon/")&&<ResearchPage key={activeKey} view={activeKey === "/dragon/tracking" ? dragonTab : "overview"} open={openStockTab}/>}
          {activeKey==="/hot-money/profiles"&&<ProfilesPage/>}
          {(activeKey==="/quant"||activeKey.startsWith("/quant/"))&&<QuantPage key={activeKey} page={activeKey.split("/")[2]??"home"}/>}
          {tabs.some((tab) => tab.key === "/reviews") && (
            <div hidden={currentTab.key !== "/reviews"}>
              <ReviewPage key={sessionStorage.getItem("gl.overview/reviews")??"default"} active={currentTab.key === "/reviews"} />
            </div>
          )}
          {tabs.some((tab) => tab.key === "/sentiment") && (
            <div hidden={currentTab.key !== "/sentiment"}>
              <SentimentPage key={sessionStorage.getItem("gl.overview/sentiment")??"default"} active={currentTab.key === "/sentiment"} />
            </div>
          )}

          {tabs.some((tab) => tab.key === "/selection") && <div hidden={currentTab.key !== "/selection"}><Smart active={activeKey==="/selection"} open={openStockTab}/></div>}
          {tabs.some((tab) => tab.key === "/screening") && (
            <div hidden={currentTab.key !== "/screening"}>
              <PageFrame title="策略筛选">
                <ScreenerPage active={currentTab.key === "/screening"} onOpenStock={openStockTab} />
              </PageFrame>
            </div>
          )}

          {tabs.some((tab) => tab.key === "/stocks") && (
            <div hidden={currentTab.key !== "/stocks"}>
              <StocksPage active={currentTab.key === "/stocks"} colorScheme={themeSettings.colorScheme} onOpenStock={openStockTab} onJobs={() => openStaticTab("/jobs")} />
            </div>
          )}
          {currentTab.key === "/monitor" && <MonitorPage navigate={openStaticTab} colorScheme={themeSettings.colorScheme} />}

          {currentTab.key === "/datasets" && (
            <DatasetsPage tasks={data.schedules ?? []} />
          )}

          {currentTab.key === "/global-settings" && <GlobalSettingsPage />}
          {(currentTab.key === "/jobs" || currentTab.key === "/tasks") && (
            <JobsPage
              key={currentTab.key}
              logsOnly={currentTab.key === "/tasks"}
              schedules={data.schedules ?? []}
              jobs={data.jobs}
              busy={busy}
              pendingPath={busy ? mutation.variables?.path : undefined}
              read={request}
              onRefresh={() => void refetch()}
              onCancelJob={(jobId) => send(`jobs/${jobId}/cancel`)}
            />
          )}

          {currentTab.key === "/security" && (
            <SecurityPage
              credentials={data.credentials}
              audit={data.audit}
              busy={busy}
              onSaveCredential={(payload) => send("credentials", payload)}
            />
          )}

          {currentTab.kind === "stock" && currentTab.symbol && (
            <StockOverviewPage
              symbol={currentTab.symbol}
              stockName={currentTab.stockName}
              primaryColor={themeSettings.primaryColor}
              onBackToWatchlist={() => openStaticTab("/watchlist")}
              onGoToSchedules={() => openStaticTab("/jobs")}
              onWatchlistMutated={() => void refetch()}
            />
          )}
        </div>
      </ProLayout>

      <ThemeDrawer
        open={themeOpen}
        settings={themeSettings}
        isDark={isDark}
        onClose={() => setThemeOpen(false)}
        onChange={onPatchTheme}
        onReset={onResetTheme}
      />
    </div>
  );
}

function RootApp() {
  const [themeSettings, setThemeSettings] = useState<ThemeSettings>(() =>
    loadThemeSettings(),
  );
  const systemDark = useSystemDark();
  const isDark =
    themeSettings.mode === "dark" ||
    (themeSettings.mode === "system" && systemDark);

  useEffect(() => {
    saveThemeSettings(themeSettings);
    document.documentElement.dataset.theme = isDark ? "dark" : "light";
    document.documentElement.style.setProperty(
      "--gl-primary",
      themeSettings.primaryColor,
    );
  }, [themeSettings, isDark]);

  const antdThemeConfig = useMemo(
    () => buildAntdTheme(themeSettings, isDark),
    [themeSettings, isDark],
  );

  const handlePatchTheme = useCallback((patch: Partial<ThemeSettings>) => {
    setThemeSettings((prev) => ({ ...prev, ...patch }));
  }, []);

  const handleResetTheme = useCallback(() => {
    setThemeSettings(DEFAULT_THEME_SETTINGS);
  }, []);

  return (
    <ConfigProvider locale={zhCN} theme={antdThemeConfig}>
      <ProConfigProvider dark={isDark}>
        <QueryClientProvider client={queryClient}>
          <App>
            <WorkspaceShell
              themeSettings={themeSettings}
              isDark={isDark}
              onPatchTheme={handlePatchTheme}
              onResetTheme={handleResetTheme}
            />
          </App>
        </QueryClientProvider>
      </ProConfigProvider>
    </ConfigProvider>
  );
}

createRoot(document.getElementById("root")!).render(<RootApp />);
