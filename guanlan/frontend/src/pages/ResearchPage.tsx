import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Card,
  Collapse,
  List,
  Popconfirm,
  Space,
  Statistic,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { request } from "../api";
import {
  Plan,
  Dashboard,
  labels,
  mb,
  dateText,
  layout,
} from "./research/model";
import { Editor, Estimate } from "./research/Subscriptions";
import { Policies } from "./research/Policies";
import { Evidence } from "./research/Evidence";

/** 数据中心的订阅、监控与证据入口。预览和浏览不会自动发起采集。 */
export function ResearchPage() {
  const report = useQuery({
    queryKey: ["collection", "research"],
    queryFn: () => request<Dashboard>("research"),
    refetchInterval: 30000,
  });
  const act = useMutation({
    mutationFn: ({
      path,
      payload,
      method,
    }: {
      path: string;
      payload?: unknown;
      method?: string;
    }) =>
      request<Plan & { status?: string; cached?: boolean; removed?: number }>(
        "research/" + path,
        method || "POST",
        payload,
      ),
    onSuccess: () => report.refetch(),
  });
  const data = report.data;
  if (!data)
    return report.isError ? (
      <Alert type="error" message={report.error.message} />
    ) : (
      <Card loading />
    );
  const active = data.hits.filter((h) => h.status === "active");
  return (
    <Card
      title="采集与证据"
      extra={
        <Button onClick={() => report.refetch()} loading={report.isFetching}>
          刷新
        </Button>
      }
    >
      <div style={layout}>
        <Statistic title="订阅证券（去重）" value={data.symbols} />
        <Statistic
          title="动态池（去重）"
          value={new Set(active.map((h) => h.symbol)).size}
          suffix={"/ " + data.options.cap}
        />
        <Statistic title="在途预留" value={mb(data.quota.reserved)} />
        <Statistic title="可用预算" value={mb(data.quota.available)} />
      </div>
      {data.quota.blocked && (
        <Alert
          type="warning"
          showIcon
          message="容量不足，已暂停新增订阅派发。释放空间或调整部署预算后重新派发。"
        />
      )}
      {act.isError && <Alert type="error" message={act.error.message} />}
      {act.isSuccess && (
        <Alert
          type="success"
          message={
            act.data?.queued
              ? "已派发 " + act.data.queued.length + " 个任务"
              : act.data?.status
                ? "探测结果 · " +
                  act.data.status +
                  (act.data.cached ? "（缓存）" : "")
                : act.data?.removed !== undefined
                  ? "已清理 " + act.data.removed + " 条到期缓存"
                  : "已保存，计划已重新计算"
          }
        />
      )}
      <Tabs
        items={[
          {
            key: "plans",
            label: "分层订阅",
            children: (
              <Space direction="vertical" size={16} style={{ width: "100%" }}>
                <Editor
                  data={data}
                  save={(payload) => act.mutate({ path: "demands", payload })}
                />
                <List
                  header={
                    <Button href="/api/v1/research/members.csv">
                      导出成员 CSV
                    </Button>
                  }
                  dataSource={data.entries}
                  renderItem={(r) => (
                    <List.Item>
                      <Space wrap>
                        <Tag>{labels[r.spec.tier]}</Tag>
                        <strong>{r.spec.name}</strong>
                        {r.spec.group || r.spec.symbols.join("、")}
                        {r.expires_at && (
                          <>
                            到期 {dateText(r.expires_at)}
                            <Button
                              onClick={() =>
                                act.mutate({
                                  path: "demands/" + r.id + "/extend",
                                  payload: { days: 7 },
                                })
                              }
                            >
                              延长七天
                            </Button>
                            <Button
                              onClick={() =>
                                act.mutate({
                                  path: "demands",
                                  payload: {
                                    tier: "light",
                                    name: r.spec.name,
                                    symbols: r.spec.symbols,
                                  },
                                })
                              }
                            >
                              另存轻养
                            </Button>
                          </>
                        )}
                        <Popconfirm
                          title="撤回此项授权并重算任务？"
                          onConfirm={() =>
                            act.mutate({
                              path: "demands/" + r.id,
                              method: "DELETE",
                            })
                          }
                        >
                          <Button danger>撤回</Button>
                        </Popconfirm>
                      </Space>
                    </List.Item>
                  )}
                />
              </Space>
            ),
          },
          {
            key: "policy",
            label: "模板与规则",
            children: (
              <Policies
                key={data.version}
                data={data}
                save={(payload) =>
                  act.mutate({ path: "options", method: "PUT", payload })
                }
              />
            ),
          },
          {
            key: "run",
            label: "预估与监控",
            children: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Button href="/api/v1/research/quality.csv">
                  导出 P0 分市场字段覆盖
                </Button>
                <Estimate plan={data} />
                <Space wrap>
                  窗口缓存 {data.cache.entries} 条 · 快照保护{" "}
                  {data.cache.protected} 条 · 可回收 {data.cache.reclaimable}{" "}
                  字节
                  <Button
                    disabled={act.isPending || !data.cache.reclaimable}
                    onClick={() => act.mutate({ path: "prune" })}
                  >
                    清理过期缓存
                  </Button>
                </Space>
                <Popconfirm
                  title="按当前授权派发，包括重算当日动态池？"
                  onConfirm={() => act.mutate({ path: "run" })}
                >
                  <Button
                    type="primary"
                    loading={act.isPending}
                    disabled={data.quota.blocked}
                  >
                    派发缺口
                  </Button>
                </Popconfirm>
                <Typography.Title level={5}>最近任务</Typography.Title>
                <Collapse
                  items={data.jobs.map((j) => ({
                    key: j.id,
                    label:
                      "#" +
                      j.id +
                      " · " +
                      j.target +
                      " · " +
                      (labels[j.state] || j.state) +
                      " " +
                      j.progress +
                      "%",
                    children: (
                      <pre style={{ whiteSpace: "pre-wrap" }}>
                        {JSON.stringify(j.result || j.error, null, 2)}
                      </pre>
                    ),
                  }))}
                />
              </Space>
            ),
          },
          {
            key: "events",
            label: "动态池",
            children: (
              <>
                <Alert
                  type="info"
                  message={
                    "共 " +
                    data.hits.length +
                    " 次命中，当前纳入 " +
                    active.length +
                    " 次。入池样本不能代表全部上榜证券。"
                  }
                />
                <Table
                  size="small"
                  rowKey={(r) => r.day + r.rule + r.symbol}
                  dataSource={data.hits}
                  scroll={{ x: 640 }}
                  columns={[
                    { title: "事件日", dataIndex: "day" },
                    { title: "规则", dataIndex: "rule" },
                    { title: "证券", dataIndex: "symbol" },
                    { title: "已过交易日", dataIndex: "elapsed" },
                    {
                      title: "状态",
                      render: (_, r) =>
                        r.status === "active" && !r.start
                          ? "回补日历不足"
                          : labels[r.status] || r.status,
                    },
                  ]}
                />
              </>
            ),
          },
          {
            key: "health",
            label: "来源健康",
            children: (
              <List
                header="最近 100 次已结束任务 · 未报错不能证明当前可用"
                dataSource={Object.entries(data.health)}
                renderItem={([name, h]) => (
                  <List.Item>
                    <Space wrap>
                      <strong>{name}</strong>
                      <Button
                        size="small"
                        disabled={
                          act.isPending || data.options.disabled.includes(name)
                        }
                        onClick={() => act.mutate({ path: "probe/" + name })}
                      >
                        探测
                      </Button>
                      {h.probe && (
                        <Tag>
                          {h.probe.dataset} · {h.probe.status} ·{" "}
                          {dateText(h.probe.at)}
                        </Tag>
                      )}
                      {data.options.disabled.includes(name) && (
                        <Tag>已停用</Tag>
                      )}
                      尝试 {h.attempts} 次 · 失败 {h.failed} 次{" "}
                      {h.last
                        ? dateText(h.last.at) + " " + (h.last.error || "未报错")
                        : "暂无记录"}
                      {h.retry_at && (
                        <Tag color="orange">冷却至 {dateText(h.retry_at)}</Tag>
                      )}
                    </Space>
                  </List.Item>
                )}
              />
            ),
          },
          {
            key: "evidence",
            label: "时点证据",
            children: <Evidence data={data} />,
          },
        ]}
      />
    </Card>
  );
}
