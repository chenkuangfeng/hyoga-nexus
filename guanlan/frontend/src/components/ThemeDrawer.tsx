import {
  Button,
  Divider,
  Drawer,
  Segmented,
  Space,
  Switch,
  Tooltip,
  Typography,
} from "antd";
import {
  CheckOutlined,
  DesktopOutlined,
  MoonOutlined,
  SunOutlined,
  UndoOutlined,
} from "@ant-design/icons";
import { COLOR_PRESETS, DEFAULT_THEME_SETTINGS } from "../theme";
import type {
  AdminLayoutMode,
  AppearanceMode,
  PriceColorScheme,
  SiderMenuType,
  SiderThemeMode,
  ThemeSettings,
} from "../types";

interface ThemeDrawerProps {
  open: boolean;
  settings: ThemeSettings;
  isDark: boolean;
  onClose: () => void;
  onChange: (patch: Partial<ThemeSettings>) => void;
  onReset: () => void;
}

/**
 * 标准 Admin 多主题与界面布局配置抽屉。
 * 修改实时生效并写入本地存储，无需刷新页面。
 */
export function ThemeDrawer({
  open,
  settings,
  isDark,
  onClose,
  onChange,
  onReset,
}: ThemeDrawerProps) {
  return (
    <Drawer
      title="主题与布局配置"
      width="min(340px, 100vw)"
      open={open}
      onClose={onClose}
      footer={
        <Button
          block
          icon={<UndoOutlined />}
          onClick={onReset}
          disabled={
            JSON.stringify(settings) === JSON.stringify(DEFAULT_THEME_SETTINGS)
          }
        >
          恢复默认配置
        </Button>
      }
    >
      <Space direction="vertical" size={20} style={{ width: "100%" }}>
        <div>
          <Typography.Text strong>外观主题模式</Typography.Text>
          <div style={{ marginTop: 10 }}>
            <Segmented
              block
              value={settings.mode}
              onChange={(val) => onChange({ mode: val as AppearanceMode })}
              options={[
                {
                  label: (
                    <Space size={4}>
                      <SunOutlined />
                      <span>浅色</span>
                    </Space>
                  ),
                  value: "light",
                },
                {
                  label: (
                    <Space size={4}>
                      <MoonOutlined />
                      <span>深色</span>
                    </Space>
                  ),
                  value: "dark",
                },
                {
                  label: (
                    <Space size={4}>
                      <DesktopOutlined />
                      <span>跟随系统</span>
                    </Space>
                  ),
                  value: "system",
                },
              ]}
            />
          </div>
        </div>

        <div>
          <Typography.Text strong>导航栏风格</Typography.Text>
          <Typography.Paragraph
            type="secondary"
            style={{ fontSize: 12, margin: "4px 0 10px" }}
          >
            {isDark
              ? "深色模式下统一启用暗色沉浸式导航"
              : "浅色模式下可组合亮色侧栏或经典深色侧栏"}
          </Typography.Paragraph>
          <Segmented
            block
            disabled={isDark}
            value={isDark ? "dark" : settings.siderTheme}
            onChange={(val) => onChange({ siderTheme: val as SiderThemeMode })}
            options={[
              { label: "亮色侧栏", value: "light" },
              { label: "暗色侧栏", value: "dark" },
            ]}
          />
        </div>

        <div>
          <Typography.Text strong>导航布局模式</Typography.Text>
          <div style={{ marginTop: 10 }}>
            <Segmented
              block
              value={settings.layout}
              onChange={(val) => onChange({ layout: val as AdminLayoutMode })}
              options={[
                { label: "左侧菜单", value: "side" },
                { label: "混合导航", value: "mix" },
                { label: "顶部菜单", value: "top" },
              ]}
            />
          </div>
        </div>

        <div>
          <Typography.Text strong>多级菜单风格</Typography.Text>
          <Typography.Paragraph
            type="secondary"
            style={{ fontSize: 12, margin: "4px 0 10px" }}
          >
            在左侧菜单与混合导航下切换分级菜单展开形式
          </Typography.Paragraph>
          <Segmented
            block
            disabled={settings.layout === "top"}
            value={settings.siderMenuType}
            onChange={(val) =>
              onChange({ siderMenuType: val as SiderMenuType })
            }
            options={[
              { label: "折叠子菜单", value: "sub" },
              { label: "分组标题", value: "group" },
            ]}
          />
        </div>

        <Divider style={{ margin: "4px 0" }} />

        <div>
          <Typography.Text strong>主题主色预设</Typography.Text>
          <div className="gl-color-grid">
            {COLOR_PRESETS.map((preset) => {
              const active =
                settings.primaryColor.toLowerCase() ===
                preset.color.toLowerCase();
              return (
                <Tooltip
                  key={preset.key}
                  title={`${preset.name} · ${preset.description}`}
                >
                  <button
                    type="button"
                    aria-label={`切换主题色为${preset.name}`}
                    aria-pressed={active}
                    className={`gl-color-swatch${active ? " active" : ""}`}
                    onClick={() => onChange({ primaryColor: preset.color })}
                  >
                    <span
                      className="gl-color-dot"
                      style={{ backgroundColor: preset.color }}
                    >
                      {active && <CheckOutlined style={{ color: "#fff" }} />}
                    </span>
                    <span className="gl-color-name">{preset.name}</span>
                  </button>
                </Tooltip>
              );
            })}
          </div>
        </div>

        <Divider style={{ margin: "4px 0" }} />

        <div>
          <Typography.Text strong>工作区与研究偏好</Typography.Text>
          <div className="gl-pref-list">
            <div className="gl-pref-row">
              <div>
                <div>多页签工作栏</div>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  保留已打开模块与多只个股日线对比页签
                </Typography.Text>
              </div>
              <Switch
                aria-label="多页签工作栏"
                checked={settings.showTabs}
                onChange={(checked) => onChange({ showTabs: checked })}
              />
            </div>

            <div className="gl-pref-row">
              <div>
                <div>紧凑高密度表格</div>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  缩小表格与卡片留白，同屏呈现更多行情记录
                </Typography.Text>
              </div>
              <Switch
                aria-label="紧凑高密度表格"
                checked={settings.compact}
                onChange={(checked) => onChange({ compact: checked })}
              />
            </div>

            <div className="gl-pref-row">
              <div>
                <div>行情涨跌配色</div>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  切换走势涨跌语义色（同时保留正负号标识）
                </Typography.Text>
              </div>
              <Segmented
                size="small"
                value={settings.colorScheme}
                onChange={(val) =>
                  onChange({ colorScheme: val as PriceColorScheme })
                }
                options={[
                  { label: "红涨绿跌", value: "cn" },
                  { label: "绿涨红跌", value: "intl" },
                ]}
              />
            </div>
          </div>
        </div>
      </Space>
    </Drawer>
  );
}
