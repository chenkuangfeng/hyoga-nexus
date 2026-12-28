import { datasetLabel } from "../collection";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Input,
  Modal,
  Space,
  Tag,
  Typography,
  message,
} from "antd";
import { queryClient, request } from "../api";
export type Dashboard = {
  licensed?: Record<string, { configured: boolean; can_save: boolean }>;
  options: { disabled: string[] };
  health: Record<
    string,
    {
      attempts: number;
      failed: number;
      last: { at: string; error: string | null } | null;
      retry_at?: string;
      probe?: {
        status: string;
        dataset: string;
        at: string;
        sample_day?: string;
      };
    }
  >;
};
const dateText = (v: string) => new Date(v).toLocaleString("zh-CN");

const platforms: Record<string, { field: string; url: string; help: string }> =
  {
    ifind: {
      field: "refresh_token",
      url: "https://quantapi.51ifind.com/",
      help: "在 iFinD 超级命令的工具中查询 refresh_token，请勿填写短期 access_token。",
    },
    tushare_pro: {
      field: "Token",
      url: "https://tushare.pro/user/token",
      help: "登录 Tushare 后，在个人主页复制接口 Token，确认账号已开通 daily 权限。",
    },
  };
export const statuses: Record<string, string> = {
  ok: "探测成功",
  waiting: "请求繁忙，请稍后再试",
  rate_limited: "请求受限，请稍后再试",
  credential_missing: "请先配置凭据",
  credential_invalid: "凭据无效，请重新配置",
  source_rejected: "平台拒绝请求，请检查凭据、权限及额度",
  denied: "访问被拒绝",
  network_error: "网络异常",
  no_data: "样本暂无数据",
  invalid_response: "响应格式异常",
  http_error: "平台请求失败",
};

/** 与计划编辑器共享最近状态，读取不触发联网探测。 */
export function useSources(enabled = true) {
  return useQuery({
    queryKey: ["collection", "research"],
    queryFn: () => request<Dashboard>("research"),
    enabled,
    refetchInterval: 30000,
  });
}

/** 配置与探测分开，输入值不进入查询缓存。 */
export function SourceManager({ names }: { names?: Record<string, string> }) {
  const report = useSources();
  const [editing, setEditing] = useState("");
  const [token, setToken] = useState("");
  const [saving, setSaving] = useState(false);
  const [search, setSearch] = useState("");
  const act = useMutation({
    mutationFn: ({ name, disabled }: { name: string; disabled?: string[] }) =>
      disabled
        ? request("research/options", "PUT", { disabled })
        : request<{ status: string }>("research/probe/" + name, "POST"),
    onSuccess: async (result, variables) => {
      if (variables.disabled) await queryClient.invalidateQueries({ queryKey: ["documents"] });
      if (
        result &&
        typeof result === "object" &&
        "status" in result &&
        result.status === "waiting"
      )
        message.warning(statuses.waiting);
      await report.refetch();
    },
  });
  const data = report.data;
  if (!data)
    return report.isError ? (
      <Alert type="error" message={report.error.message} />
    ) : (
      <Card loading />
    );
  const labels: Record<string, string> = { ...names, baostock: "证券宝" };
  const close = () => {
    setEditing("");
    setToken("");
  };
  const save = async () => {
    setSaving(true);
    try {
      if (
        !(await request("credentials", "POST", {
          name: editing,
          value: token.trim(),
        }))
      )
        return;
      close();
      message.success("凭据已加密保存，可手动探测连接");
      await Promise.all([
        report.refetch(),
        queryClient.invalidateQueries({ queryKey: ["workspace"] }),
      ]);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const disabled = data.options.disabled;
  const sources = Object.keys(data.health).filter((k) =>
    [k, labels[k]]
      .join(" ")
      .toLowerCase()
      .includes(search.trim().toLowerCase()),
  );
  const card = (name: string) => {
    const h = data.health[name],
      account = data.licensed?.[name];
    const off = disabled.includes(name),
      probe = h.probe;
    const busy = act.isPending && act.variables?.name === name;
    return (
      <Card key={name} size="small">
        <Space direction="vertical" style={{ width: "100%" }}>
          <Space wrap>
            <strong>{labels[name] ?? name}</strong>
            <Typography.Text type="secondary">{name}</Typography.Text>
            {off && <Tag>已停用</Tag>}
            {account && (
              <Tag color={account.configured ? "blue" : "default"}>
                {account.configured ? "已配置" : "未配置"}
              </Tag>
            )}
            {h.retry_at && (
              <Tag color="orange">冷却至 {dateText(h.retry_at)}</Tag>
            )}
          </Space>
          {account && !account.can_save && (
            <Alert
              type="warning"
              message="请先在服务端设置 GUANLAN_MASTER_KEY"
            />
          )}
          <Typography.Text type="secondary">
            {h.attempts
              ? `尝试 ${h.attempts} 次 · 失败 ${h.failed} 次`
              : "暂无任务记录"}
            {h.last &&
              ` · 最近一次 ${dateText(h.last.at)} ${h.last.error ? (statuses[h.last.error] ?? h.last.error) : "成功"}`}
          </Typography.Text>
          {probe && (
            <div>
              <Tag color={probe.status === "ok" ? "green" : "orange"}>
                {statuses[probe.status] ?? probe.status}
              </Tag>
              {datasetLabel(probe.dataset)} · {dateText(probe.at)}
            </div>
          )}
          <Space wrap>
            {account && (
              <Button
                type={account.configured ? "default" : "primary"}
                disabled={!account.can_save || act.isPending}
                onClick={() => setEditing(name)}
              >
                {account.configured ? "更换凭据" : "配置凭据"}
              </Button>
            )}
            <Button
              disabled={
                off ||
                (!!account && (!account.configured || !account.can_save)) ||
                act.isPending
              }
              loading={busy && !act.variables.disabled}
              onClick={() => act.mutate({ name })}
            >
              探测
            </Button>
            <Button
              type="text"
              danger={!off}
              disabled={act.isPending || report.isFetching}
              onClick={() =>
                act.mutate({
                  name,
                  disabled: off
                    ? disabled.filter((v) => v !== name)
                    : [...disabled, name],
                })
              }
            >
              {off ? "启用来源" : "停用来源"}
            </Button>
          </Space>
        </Space>
      </Card>
    );
  };
  const paid = sources.filter((k) => data.licensed?.[k]);
  const free = sources.filter((k) => !data.licensed?.[k]);
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Input.Search
        allowClear
        aria-label="搜索来源"
        placeholder="搜索平台名称或标识"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      <Typography.Text type="secondary">
        统计最近 100 次已结束任务。停用会影响所有计划、自选刷新和手动探测。
      </Typography.Text>
      {act.isError && <Alert type="error" message={act.error.message} />}
      {!!paid.length && (
        <>
          <strong>授权平台 · 沪深 A 股不复权日线</strong>
          <Alert
            showIcon
            type="info"
            message="保存凭据后，在计划配置的「数据来源」中选择平台。自动择源不会调用授权平台。"
            description="探测使用贵州茅台近 10 天的日线，可能消耗额度。探测成功仅代表该样本可用。"
          />
          {paid.map(card)}
        </>
      )}
      {!!free.length && (
        <>
          <strong>公开与本地来源</strong>
          {free.map(card)}
        </>
      )}
      {!sources.length && <Typography.Text>没有匹配的来源</Typography.Text>}
      <Modal
        open={!!editing}
        title={labels[editing]}
        okText="加密保存"
        cancelText="取消"
        confirmLoading={saving}
        okButtonProps={{ disabled: !token.trim() }}
        onOk={save}
        onCancel={() => {
          if (!saving) close();
        }}
        destroyOnHidden
      >
        {editing && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Typography.Text>{platforms[editing].help}</Typography.Text>
            <a href={platforms[editing].url} target="_blank" rel="noreferrer">
              前往平台获取凭据 ↗
            </a>
            <Input.Password
              aria-label={platforms[editing].field}
              autoComplete="new-password"
              maxLength={4096}
              placeholder={platforms[editing].field}
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
            <Typography.Text type="secondary">
              服务端加密保存，不回显原值。更换后使用该平台的计划将使用新凭据。
            </Typography.Text>
          </Space>
        )}
      </Modal>
    </Space>
  );
}
