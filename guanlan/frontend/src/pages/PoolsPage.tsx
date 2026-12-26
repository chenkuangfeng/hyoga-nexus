import { useState } from "react";
import {
  Button,
  Form,
  Input,
  Modal,
  Popconfirm,
  Segmented,
  Space,
  Statistic,
  Tag,
  Typography,
} from "antd";
import {
  DeleteOutlined,
  PlayCircleOutlined,
  PlusOutlined,
} from "@ant-design/icons";
import {
  PageContainer,
  ProCard,
  ProTable,
  type ProColumns,
} from "@ant-design/pro-components";
import type { Pool, PoolMode } from "../types";

interface PoolsPageProps {
  pools: Pool[];
  busy: boolean;
  refreshing: boolean;
  onRefresh: () => void;
  onCreatePool: (payload: {
    name: string;
    mode: PoolMode;
    symbols: string[];
  }) => void;
  onDeletePool: (id: number) => void;
  onGeneratePlan: () => void;
}

/**
 * 股票清单管理页。
 * 使用受控 ProTable 展示分层股票清单，避免内置轮询与 TanStack Query 重复发请求。
 */
export function PoolsPage({
  pools,
  busy,
  refreshing,
  onRefresh,
  onCreatePool,
  onDeletePool,
  onGeneratePlan,
}: PoolsPageProps) {
  const [modalOpen, setModalOpen] = useState(false);

  const deepCount = pools.filter((p) => p.mode === "deep").length;
  const lightCount = pools.length - deepCount;
  const uniqueSymbols = new Set(pools.flatMap((p) => p.symbols)).size;

  const columns: ProColumns<Pool>[] = [
    {
      title: "名称",
      dataIndex: "name",
      width: 180,
      render: (_, record) => (
        <Typography.Text strong>{record.name}</Typography.Text>
      ),
    },
    {
      title: "模板",
      dataIndex: "mode",
      width: 150,
      render: (_, record) => (
        <Tag color={record.mode === "deep" ? "cyan" : "blue"}>
          {record.mode === "deep" ? "精养 · 10 年" : "轻养 · 3 年"}
        </Tag>
      ),
    },
    {
      title: "证券数量",
      key: "count",
      width: 100,
      align: "right",
      render: (_, record) => (
        <span className="gl-tabular">{record.symbols.length}</span>
      ),
    },
    {
      title: "证券代码",
      key: "symbols",
      render: (_, record) => (
        <Space size={[6, 6]} wrap>
          {record.symbols.map((sym) => (
            <Tag key={sym} bordered={false} className="gl-symbol-tag">
              {sym}
            </Tag>
          ))}
        </Space>
      ),
    },
    {
      title: "操作",
      key: "actions",
      width: 100,
      align: "right",
      render: (_, record) => (
        <Popconfirm
          title="删除这份清单？历史计划将保留。"
          onConfirm={() => onDeletePool(record.id)}
        >
          <Button type="link" danger size="small" icon={<DeleteOutlined />}>
            删除
          </Button>
        </Popconfirm>
      ),
    },
  ];

  return (
    <PageContainer
      title="股票清单管理"
      subTitle="维护沪深京港轻养（3年）与精养（10年）股票清单；计划只做离线合并预览，前往「数据中心 → 行情数据」可同步日线。"
      extra={[
        <Button
          key="plan"
          icon={<PlayCircleOutlined />}
          loading={busy}
          disabled={!pools.length}
          onClick={onGeneratePlan}
        >
          生成采集计划
        </Button>,
        <Button
          key="create"
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => setModalOpen(true)}
        >
          新建清单
        </Button>,
      ]}
    >
      <div className="gl-stats-grid">
        <ProCard bordered>
          <Statistic
            title="清单数量"
            value={pools.length}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="精养清单（10年）"
            value={deepCount}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="轻养清单（3年）"
            value={lightCount}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
        <ProCard bordered>
          <Statistic
            title="覆盖唯一股票"
            value={uniqueSymbols}
            valueStyle={{ fontVariantNumeric: "tabular-nums" }}
          />
        </ProCard>
      </div>

      <ProTable<Pool>
        headerTitle="我的清单"
        rowKey="id"
        search={false}
        pagination={false}
        loading={refreshing}
        dataSource={pools}
        columns={columns}
        scroll={{ x: 560 }}
        options={{
          reload: onRefresh,
          density: true,
          setting: true,
        }}
        locale={{ emptyText: "新建第一份清单，添加你关注的股票" }}
      />

      <Modal
        open={modalOpen}
        destroyOnHidden
        footer={null}
        title="新建清单"
        onCancel={() => setModalOpen(false)}
      >
        <Form
          layout="vertical"
          initialValues={{ mode: "light" as PoolMode }}
          onFinish={(values: {
            name: string;
            mode: PoolMode;
            symbols: string;
          }) => {
            onCreatePool({
              name: values.name.trim(),
              mode: values.mode,
              symbols: values.symbols
                .trim()
                .toUpperCase()
                .split(/[\s,，、]+/)
                .filter(Boolean),
            });
            setModalOpen(false);
          }}
        >
          <Form.Item
            label="名称"
            name="name"
            rules={[{ required: true, message: "请输入清单名称" }]}
          >
            <Input maxLength={48} placeholder="例如 核心观察" />
          </Form.Item>
          <Form.Item label="采集模板" name="mode">
            <Segmented
              options={[
                { label: "轻养 · 3 年", value: "light" },
                { label: "精养 · 10 年", value: "deep" },
              ]}
            />
          </Form.Item>
          <Form.Item
            label="证券代码（空格或逗号分隔）"
            name="symbols"
            rules={[{ required: true, message: "请输入至少一个证券代码" }]}
          >
            <Input.TextArea
              rows={4}
              placeholder="SH.600519 SZ.000001 BJ.920001 HK.00700"
            />
          </Form.Item>
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
            <Button onClick={() => setModalOpen(false)}>取消</Button>
            <Button type="primary" htmlType="submit" loading={busy}>
              保存
            </Button>
          </div>
        </Form>
      </Modal>
    </PageContainer>
  );
}
