import type { ReactNode } from "react";
import { Button, Dropdown, Tabs, Tooltip, type MenuProps } from "antd";
import {
  CloseCircleOutlined,
  CloseOutlined,
  FilterOutlined,
  ColumnWidthOutlined,
  DownOutlined,
  HistoryOutlined,
  ScheduleOutlined,
  SettingOutlined,
  LineChartOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  StarOutlined,
  StockOutlined,
} from "@ant-design/icons";
import type { StaticTabKey, TabKey, WorkspaceTab } from "../types";

export interface TabCounters {
  watchlist?: number;
  quotes?: number;
  jobs: number;
  runningJobs: number;
  credentials: number;
}

interface WorkspaceTabsProps {
  tabs: WorkspaceTab[];
  activeKey: TabKey;
  counters: TabCounters;
  refreshing?: boolean;
  onSelect: (key: TabKey) => void;
  onClose: (key: TabKey) => void;
  onCloseOthers: (key: TabKey) => void;
  onCloseRight: (key: TabKey) => void;
  onCloseAll: () => void;
  onRefresh: () => void;
}

function getTabIcon(key: TabKey): ReactNode {
  switch (key) {
    case "/watchlist":
      return <StarOutlined />;
    case "/hot-money":
    case "/hot-money/boards":
    case "/hot-money/profiles":
    case "/hot-money/history":
    case "/hot-money/lab":
    case "/reviews":
    case "/sentiment":
      return <LineChartOutlined />;
    case "/quant":
    case "/selection":
    case "/screening":
      return <FilterOutlined />;
    case "/datasets":
      return <StockOutlined />;
    case "/jobs":
      return <ScheduleOutlined />;
    case "/global-settings":
      return <SettingOutlined />;
    case "/tasks":
      return <HistoryOutlined />;
    case "/security":
      return <SafetyCertificateOutlined />;
    default:
      return <LineChartOutlined />;
  }
}

/**
 * 为已打开页签生成带实时摘要的标签文本。
 * 既让多页签栏直观反映各模块条目/运行状态，又使页签文本与左侧导航菜单精确文本自然区分。
 */
function formatTabLabel(tab: WorkspaceTab, counters: TabCounters): string {
  if (tab.kind === "stock") {
    return tab.stockName ? `${tab.symbol} · ${tab.stockName}` : `${tab.symbol}`;
  }
  switch (tab.key as StaticTabKey) {
    case "/watchlist":
      return counters.watchlist !== undefined
        ? `${tab.title} (${counters.watchlist})`
        : tab.title;
    case "/datasets":
      return counters.quotes !== undefined
        ? `${tab.title} (${counters.quotes})`
        : `${tab.title} · 本地`;
    case "/jobs":
      return tab.title;
    case "/monitor":
    case "/stocks":
    case "/hot-money":
    case "/hot-money/boards":
    case "/hot-money/profiles":
    case "/hot-money/history":
    case "/hot-money/lab":
    case "/reviews":
    case "/sentiment":
    case "/quant":
    case "/selection":
    case "/screening":
    case "/global-settings":
      return tab.title;
    case "/tasks":
      return counters.runningJobs > 0
        ? `${tab.title} (${counters.runningJobs} 运行中)`
        : `${tab.title} (${counters.jobs})`;
    case "/security":
      return `${tab.title} (${counters.credentials})`;
    default: return tab.title;
  }
}

/**
 * 标准 Admin 可关闭多页签工作区栏。
 * 支持单击切换、关闭按钮关闭、右键菜单（刷新/关闭当前/关闭其他/关闭右侧）以及右侧集中操作菜单。
 */
export function WorkspaceTabs({
  tabs,
  activeKey,
  counters,
  refreshing = false,
  onSelect,
  onClose,
  onCloseOthers,
  onCloseRight,
  onCloseAll,
  onRefresh,
}: WorkspaceTabsProps) {
  const canCloseTab = (tab: WorkspaceTab) =>
    tabs.length > 1 || tab.key !== "/overview";

  const buildContextMenu = (target: WorkspaceTab): MenuProps["items"] => {
    const index = tabs.findIndex((t) => t.key === target.key);
    const hasRight = index >= 0 && index < tabs.length - 1;
    const hasOthers = tabs.length > 1;
    return [
      {
        key: "refresh",
        icon: <ReloadOutlined />,
        label: "刷新当前数据",
        onClick: () => {
          if (target.key !== activeKey) onSelect(target.key);
          onRefresh();
        },
      },
      { type: "divider" },
      {
        key: "close-current",
        icon: <CloseOutlined />,
        label: "关闭页签",
        disabled: !canCloseTab(target),
        onClick: () => onClose(target.key),
      },
      {
        key: "close-others",
        icon: <ColumnWidthOutlined />,
        label: "关闭其他页签",
        disabled: !hasOthers,
        onClick: () => onCloseOthers(target.key),
      },
      {
        key: "close-right",
        icon: <CloseCircleOutlined />,
        label: "关闭右侧页签",
        disabled: !hasRight,
        onClick: () => onCloseRight(target.key),
      },
      {
        key: "close-all",
        icon: <CloseCircleOutlined />,
        label: "关闭全部回首页",
        disabled: tabs.length === 1 && tabs[0].key === "/watchlist",
        onClick: () => onCloseAll(),
      },
    ];
  };

  const activeTab = tabs.find((t) => t.key === activeKey) ?? tabs[0];

  return (
    <div className="gl-tabs-bar" role="region" aria-label="已打开工作页签">
      <Tabs
        type="editable-card"
        hideAdd
        size="small"
        activeKey={activeKey}
        onChange={(key) => onSelect(key as TabKey)}
        onEdit={(targetKey, action) => {
          if (action === "remove" && typeof targetKey === "string") {
            onClose(targetKey as TabKey);
          }
        }}
        items={tabs.map((tab) => ({
          key: tab.key,
          closable: canCloseTab(tab),
          closeIcon: (
            <CloseOutlined
              aria-label={`关闭 ${tab.title}`}
              className="gl-tab-close-icon"
            />
          ),
          label: (
            <Dropdown
              menu={{ items: buildContextMenu(tab) }}
              trigger={["contextMenu"]}
            >
              <span className="gl-tab-label">
                {getTabIcon(tab.key)}
                <span>{formatTabLabel(tab, counters)}</span>
              </span>
            </Dropdown>
          ),
        }))}
        tabBarExtraContent={{
          right: (
            <div className="gl-tabs-extra">
              <Tooltip title="刷新当前工作台数据">
                <Button
                  type="text"
                  size="small"
                  aria-label="刷新数据"
                  icon={<ReloadOutlined spin={refreshing} />}
                  onClick={onRefresh}
                />
              </Tooltip>
              {activeTab && (
                <Dropdown
                  menu={{ items: buildContextMenu(activeTab) }}
                  placement="bottomRight"
                >
                  <Button
                    type="text"
                    size="small"
                    aria-label="页签操作菜单"
                    icon={<DownOutlined />}
                  />
                </Dropdown>
              )}
            </div>
          ),
        }}
      />
    </div>
  );
}
