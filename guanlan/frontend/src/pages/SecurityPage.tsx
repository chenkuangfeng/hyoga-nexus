import { PageFrame } from "../features/shared/PageFrame";
import { useState } from "react";
import {
  Button,
  Empty,
  Form,
  Input,
  Drawer,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { KeyOutlined, SafetyCertificateOutlined } from "@ant-design/icons";
import { ProCard } from "@ant-design/pro-components";
import type { AuditEntry } from "../types";

const AUDIT_LABELS: Record<string, string> = {
  screen_group_added: "将筛选结果加入分组",
  screen_created: "保存选股策略",
  screen_updated: "修改选股策略",
  screen_deleted: "删除选股策略",
  login: "登录工作台",
  logout: "退出登录",
  pool_created: "新建股票清单",
  pool_deleted: "删除股票清单",
  credential_saved: "保存或轮换数据源凭据",
  plan_submitted: "提交采集计划预览",
  daily_submitted: "提交日线同步任务",
  daily_succeeded: "日线同步完成",
  daily_partial: "日线同步部分完成",
  daily_failed: "日线同步失败",
  job_cancelled: "停止或取消后台任务",
  daily_enabled: "开启日线自动同步调度",
  daily_disabled: "停用日线自动同步调度",
};

function formatAuditLabel(action: string): string {
  if (AUDIT_LABELS[action]) return AUDIT_LABELS[action];
  if (action.startsWith("schedule_updated:")) {
    return `更新计划任务配置（${action.slice("schedule_updated:".length)}）`;
  }
  return action;
}

interface SecurityPageProps {
  credentials: string[];
  audit: AuditEntry[];
  busy: boolean;
  onSaveCredential: (payload: { name: string; value: string }) => void;
}

/**
 * 数据源加密凭据与安全审计页。
 * 遵循前端安全边界：密钥只做一次性提交，不回显明文或掩码值。
 */
export function SecurityPage({
  credentials,
  audit,
  busy,
  onSaveCredential,
}: SecurityPageProps) {
  const [drawerOpen, setDrawerOpen] = useState(false);

  return (
    <PageFrame
      title="凭据与审计"
      description="仅展示凭据标识。保存同名凭据将替换原凭据。"
      actions={[
        <Button
          key="save-key"
          type="primary"
          icon={<KeyOutlined />}
          onClick={() => setDrawerOpen(true)}
        >
          保存凭据
        </Button>,
      ]}
    >
      <div className="gl-security-grid">
        <ProCard
          title={
            <Space size={6}>
              <SafetyCertificateOutlined />
              <span>已配置的数据源凭据</span>
            </Space>
          }
          bordered
          extra={
            <Typography.Text type="secondary">
              共 {credentials.length} 项
            </Typography.Text>
          }
        >
          {credentials.length > 0 ? (
            <Space size={[8, 8]} wrap>
              {credentials.map((name) => (
                <Tag
                  key={name}
                  icon={<KeyOutlined />}
                  color="processing"
                  style={{ padding: "4px 10px", fontSize: 13 }}
                >
                  {name}
                </Tag>
              ))}
            </Space>
          ) : (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="尚未保存扩展数据源凭据；默认公开源无需配置密钥即可使用"
            />
          )}
        </ProCard>

        <ProCard
          title="最近安全审计记录"
          bordered
          extra={
            <Typography.Text type="secondary">最近 10 条操作</Typography.Text>
          }
        >
          <Table<AuditEntry & { idx: number }>
            size="small"
            rowKey="idx"
            pagination={false}
            scroll={{ x: 420 }}
            dataSource={audit.map((item, idx) => ({ ...item, idx }))}
            locale={{ emptyText: "暂无审计记录" }}
            columns={[
              {
                title: "时间",
                dataIndex: "at",
                width: 190,
                render: (at: string) => (
                  <span className="gl-tabular">
                    {new Date(at).toLocaleString()}
                  </span>
                ),
              },
              {
                title: "操作内容",
                dataIndex: "action",
                render: (action: string) => (
                  <Space size={8}>
                    <span>{formatAuditLabel(action)}</span>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {action}
                    </Typography.Text>
                  </Space>
                ),
              },
            ]}
          />
        </ProCard>
      </div>

      <Drawer
        width="min(440px, 100vw)"
        open={drawerOpen}
        destroyOnHidden
        footer={null}
        title="保存数据源凭据"
        onClose={() => setDrawerOpen(false)}
      >
        <Form
          layout="vertical"
          onFinish={(values: { name: string; value: string }) => {
            onSaveCredential({
              name: values.name.trim(),
              value: values.value,
            });
            setDrawerOpen(false);
          }}
        >
          <Form.Item
            label="名称"
            name="name"
            rules={[
              { required: true, message: "请输入凭据标识名称" },
              {
                pattern: /^[a-zA-Z0-9_-]{1,48}$/,
                message: "仅允许英文、数字、下划线或短横线（1-48 位）",
              },
            ]}
          >
            <Input
              maxLength={48}
              placeholder="英文、数字、下划线或短横线，例如 tushare_token"
            />
          </Form.Item>
          <Form.Item
            label="密钥"
            name="value"
            rules={[{ required: true, message: "请输入凭据密钥" }]}
          >
            <Input.Password
              autoComplete="off"
              placeholder="保存后不可回显明文"
            />
          </Form.Item>
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
            <Button onClick={() => setDrawerOpen(false)}>取消</Button>
            <Button type="primary" htmlType="submit" loading={busy}>
              保存
            </Button>
          </div>
        </Form>
      </Drawer>
    </PageFrame>
  );
}
