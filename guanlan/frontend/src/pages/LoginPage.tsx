import { Button, Form, Input, Space, Tooltip, Typography } from "antd";
import { BgColorsOutlined, LockOutlined, MoonOutlined, SunOutlined } from "@ant-design/icons";
import { ProCard } from "@ant-design/pro-components";
import { Brand } from "../components/Brand";
import type { ThemeSettings } from "../types";

interface LoginPageProps {
  busy: boolean;
  isDark: boolean;
  themeSettings: ThemeSettings;
  onToggleDark: () => void;
  onOpenTheme: () => void;
  onLogin: (values: { password: string }) => void;
}

/**
 * 独立研究工作台登录页。
 * 同样接入全局多主题系统，支持在登录前切换深浅色或打开主题配置面板。
 */
export function LoginPage({
  busy,
  isDark,
  themeSettings,
  onToggleDark,
  onOpenTheme,
  onLogin,
}: LoginPageProps) {
  return (
    <main className={`gl-login${isDark ? " gl-login-dark" : ""}`}>
      <div className="gl-login-toolbar">
        <Space size={6}>
          <Tooltip title={isDark ? "切换为浅色模式" : "切换为深色模式"}>
            <Button
              type="text"
              aria-label="切换明暗主题"
              icon={isDark ? <SunOutlined /> : <MoonOutlined />}
              onClick={onToggleDark}
            />
          </Tooltip>
          <Tooltip title="主题与布局配置">
            <Button
              type="text"
              aria-label="打开主题配置"
              icon={<BgColorsOutlined />}
              onClick={onOpenTheme}
            />
          </Tooltip>
        </Space>
      </div>

      <ProCard className="gl-login-card" bordered boxShadow>
        <div className="gl-login-header">
          <Brand
            primaryColor={themeSettings.primaryColor}
            lightText={isDark}
          />
          <Typography.Title level={1} style={{ fontSize: 20, margin: "16px 0 4px" }}>
            登录个人工作台
          </Typography.Title>
          <Typography.Text type="secondary">
            独立双市场股票研究、计划任务与历史日线工作台
          </Typography.Text>
        </div>

        <Form
          layout="vertical"
          onFinish={onLogin}
          requiredMark={false}
          style={{ marginTop: 24 }}
        >
          <Form.Item
            label="工作台密码"
            name="password"
            rules={[{ required: true, message: "请输入工作台密码" }]}
          >
            <Input.Password
              prefix={<LockOutlined />}
              autoComplete="current-password"
              size="large"
              placeholder="请输入初始化设置的工作台密码"
            />
          </Form.Item>
          <Button
            loading={busy}
            size="large"
            block
            type="primary"
            htmlType="submit"
            style={{ marginTop: 8 }}
          >
            登录
          </Button>
        </Form>
      </ProCard>
    </main>
  );
}
