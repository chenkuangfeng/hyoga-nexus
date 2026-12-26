import { useEffect, useState } from "react";
import { theme as antdTheme, type ThemeConfig } from "antd";
import type { ProLayoutProps } from "@ant-design/pro-components";
import type { ThemeSettings } from "./types";

const STORAGE_KEY = "guanlan:theme-settings:v1";

export interface ColorPreset {
  key: string;
  name: string;
  color: string;
  description: string;
}

/** 面向金融研究与量化工作台的主题色预设（在亮/暗背景下均满足可读性要求）。 */
export const COLOR_PRESETS: ColorPreset[] = [
  {
    key: "guanlan-teal",
    name: "观澜青",
    color: "#087c72",
    description: "默认品牌主色，沉稳低视觉疲劳",
  },
  {
    key: "admin-blue",
    name: "标准蓝",
    color: "#1677ff",
    description: "经典 ProComponents 中后台蓝",
  },
  {
    key: "jade-green",
    name: "翡翠绿",
    color: "#13855f",
    description: "清新研究终端配色",
  },
  {
    key: "quant-indigo",
    name: "量化靛",
    color: "#2f54eb",
    description: "高辨识度数据图表靛蓝",
  },
  {
    key: "amber-gold",
    name: "琥珀金",
    color: "#c87d0a",
    description: "宏观行情终端暖金配色",
  },
  {
    key: "plum-purple",
    name: "暮光紫",
    color: "#722ed1",
    description: "多因子策略实验室配色",
  },
];

export const DEFAULT_THEME_SETTINGS: ThemeSettings = {
  mode: "light",
  siderTheme: "light",
  siderMenuType: "sub",
  layout: "side",
  primaryColor: "#087c72",
  compact: false,
  showTabs: true,
  colorScheme: "cn",
};

/** 从本地存储读取用户主题配置，非法字段自动回退默认值。 */
export function loadThemeSettings(): ThemeSettings {
  if (typeof window === "undefined") return DEFAULT_THEME_SETTINGS;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_THEME_SETTINGS;
    const parsed = JSON.parse(raw) as Partial<ThemeSettings>;
    return {
      mode:
        parsed.mode === "light" ||
        parsed.mode === "dark" ||
        parsed.mode === "system"
          ? parsed.mode
          : DEFAULT_THEME_SETTINGS.mode,
      siderTheme:
        parsed.siderTheme === "dark" || parsed.siderTheme === "light"
          ? parsed.siderTheme
          : DEFAULT_THEME_SETTINGS.siderTheme,
      siderMenuType:
        parsed.siderMenuType === "group" || parsed.siderMenuType === "sub"
          ? parsed.siderMenuType
          : DEFAULT_THEME_SETTINGS.siderMenuType,
      layout:
        parsed.layout === "side" ||
        parsed.layout === "mix" ||
        parsed.layout === "top"
          ? parsed.layout
          : DEFAULT_THEME_SETTINGS.layout,
      primaryColor:
        typeof parsed.primaryColor === "string" &&
        /^#[0-9a-fA-F]{6}$/.test(parsed.primaryColor)
          ? parsed.primaryColor
          : DEFAULT_THEME_SETTINGS.primaryColor,
      compact:
        typeof parsed.compact === "boolean"
          ? parsed.compact
          : DEFAULT_THEME_SETTINGS.compact,
      showTabs:
        typeof parsed.showTabs === "boolean"
          ? parsed.showTabs
          : DEFAULT_THEME_SETTINGS.showTabs,
      colorScheme:
        parsed.colorScheme === "intl" || parsed.colorScheme === "cn"
          ? parsed.colorScheme
          : DEFAULT_THEME_SETTINGS.colorScheme,
    };
  } catch {
    return DEFAULT_THEME_SETTINGS;
  }
}

export function saveThemeSettings(settings: ThemeSettings): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // 隐私模式或存储配额受限时忽略持久化异常，不影响当前会话体验
  }
}

/** 订阅操作系统 `prefers-color-scheme: dark` 变化。 */
export function useSystemDark(): boolean {
  const [systemDark, setSystemDark] = useState<boolean>(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-color-scheme: dark)").matches
      : false,
  );

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function")
      return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const listener = (event: MediaQueryListEvent) => setSystemDark(event.matches);
    media.addEventListener("change", listener);
    return () => media.removeEventListener("change", listener);
  }, []);

  return systemDark;
}

/** 构建 Ant Design 5 ConfigProvider 主题对象，组合亮暗算法与紧凑密度算法。 */
export function buildAntdTheme(
  settings: ThemeSettings,
  isDark: boolean,
): ThemeConfig {
  const algorithms = [
    isDark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
  ];
  if (settings.compact) {
    algorithms.push(antdTheme.compactAlgorithm);
  }
  return {
    algorithm: algorithms,
    token: {
      colorPrimary: settings.primaryColor,
      borderRadius: 8,
      wireframe: false,
      fontFamily:
        '-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif',
    },
    components: {
      Layout: {
        bodyBg: isDark ? "#0b111b" : "#f4f7f9",
      },
      Card: {
        borderRadiusLG: 12,
      },
      Table: {
        borderRadius: 8,
      },
    },
  };
}

/**
 * 构建 ProLayout 专属 Design Token。
 * 支持浅色内容区搭配亮色侧栏或经典深色侧栏（`siderTheme === "dark"`），以及全局深色模式。
 */
export function buildProLayoutToken(
  settings: ThemeSettings,
  isDark: boolean,
): ProLayoutProps["token"] {
  if (isDark) {
    return {
      bgLayout: "#0b111b",
      header: {
        colorBgHeader: "#111927",
        colorHeaderTitle: "#f0f6fc",
        colorTextMenu: "#9fb0c3",
        colorTextMenuSelected: "#ffffff",
        colorBgMenuItemSelected: "rgba(255, 255, 255, 0.09)",
        colorTextRightActionsItem: "#cbd5e1",
      },
      sider: {
        colorMenuBackground: "#111927",
        colorTextMenuTitle: "#f0f6fc",
        colorTextMenu: "#9fb0c3",
        colorTextMenuItemHover: "#ffffff",
        colorTextMenuSelected: "#ffffff",
        colorBgMenuItemHover: "rgba(255, 255, 255, 0.06)",
        colorBgMenuItemSelected: settings.primaryColor,
        colorMenuItemDivider: "rgba(255, 255, 255, 0.08)",
      },
      pageContainer: {
        paddingBlockPageContainerContent: 16,
        paddingInlinePageContainerContent: 20,
      },
    };
  }

  if (settings.siderTheme === "dark") {
    return {
      bgLayout: "#f4f7f9",
      header: {
        colorBgHeader: settings.layout === "top" ? "#0f1c2e" : "#ffffff",
        colorHeaderTitle: settings.layout === "top" ? "#ffffff" : "#162e42",
        colorTextMenu: settings.layout === "top" ? "#cbd5e1" : "#475569",
        colorTextMenuSelected:
          settings.layout === "top" ? "#ffffff" : settings.primaryColor,
      },
      sider: {
        colorMenuBackground: "#0f1c2e",
        colorTextMenuTitle: "#ffffff",
        colorTextMenu: "rgba(255, 255, 255, 0.74)",
        colorTextMenuItemHover: "#ffffff",
        colorTextMenuSelected: "#ffffff",
        colorBgMenuItemHover: "rgba(255, 255, 255, 0.08)",
        colorBgMenuItemSelected: settings.primaryColor,
        colorMenuItemDivider: "rgba(255, 255, 255, 0.1)",
      },
      pageContainer: {
        paddingBlockPageContainerContent: 16,
        paddingInlinePageContainerContent: 20,
      },
    };
  }

  return {
    bgLayout: "#f4f7f9",
    header: {
      colorBgHeader: "#ffffff",
      colorHeaderTitle: "#162e42",
      colorTextMenu: "#475569",
      colorTextMenuSelected: settings.primaryColor,
    },
    sider: {
      colorMenuBackground: "#ffffff",
      colorTextMenuTitle: "#162e42",
      colorTextMenu: "#3c5164",
      colorTextMenuItemHover: settings.primaryColor,
      colorTextMenuSelected: settings.primaryColor,
      colorBgMenuItemHover: "rgba(8, 124, 114, 0.06)",
      colorBgMenuItemSelected: `${settings.primaryColor}18`,
      colorMenuItemDivider: "#e5edf2",
    },
    pageContainer: {
      paddingBlockPageContainerContent: 16,
      paddingInlinePageContainerContent: 20,
    },
  };
}
