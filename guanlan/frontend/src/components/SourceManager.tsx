import { datasetLabel } from "../collection";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, List, Space, Tag } from "antd";
import { request } from "../api";
export type Dashboard = {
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

/** 打开抽屉仅查看已记录健康状态，手动探测才会联网。 */
export function SourceManager({ names }: { names?: Record<string, string> }) {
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
    }) => request<unknown>("research/" + path, method || "POST", payload),
    onSuccess: () => report.refetch(),
  });
  const data = report.data;
  const labels: Record<string, string> = { ...names, baostock: "证券宝" };
  if (!data)
    return report.isError ? (
      <Alert type="error" message={report.error.message} />
    ) : (
      <Card loading />
    );
  return (
    <>
      {act.isError && <Alert type="error" message={act.error.message} />}
      <List
        header="最近 100 次已结束任务。停用来源会影响所有计划、自选刷新和手动探测。"
        dataSource={Object.entries(data.health)}
        renderItem={([name, h]) => (
          <List.Item>
            <Space wrap>
              <strong>{labels[name] ?? name}</strong>
              {labels[name] && labels[name] !== name && <Tag>{name}</Tag>}
              <Button
                size="small"
                disabled={act.isPending || data.options.disabled.includes(name)}
                onClick={() => act.mutate({ path: "probe/" + name })}
              >
                探测
              </Button>
              <Button
                size="small"
                disabled={act.isPending || report.isFetching}
                onClick={() =>
                  act.mutate({
                    path: "options",
                    method: "PUT",
                    payload: {
                      disabled: data.options.disabled.includes(name)
                        ? data.options.disabled.filter((v) => v !== name)
                        : [...data.options.disabled, name],
                    },
                  })
                }
              >
                {data.options.disabled.includes(name) ? "启用来源" : "停用来源"}
              </Button>
              {h.probe && (
                <Tag>
                  {datasetLabel(h.probe.dataset)} · {h.probe.status} · {dateText(h.probe.at)}
                </Tag>
              )}
              {data.options.disabled.includes(name) && <Tag>已停用</Tag>}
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
    </>
  );
}
