import { useQuery } from "@tanstack/react-query";
import { Collapse, Flex, Tag, Button, App } from "antd";
import { request } from "../../api";
import { states, type Run, type Plan } from "./work";

/** 与工作台共用后台队列。任务号在采集和工作台两个队列中各自唯一。 */
export function TaskSummary({ logs }: { logs: boolean }) {
  const { message } = App.useApp();
  const q = useQuery({
    queryKey: ["workbench", "summary"],
    queryFn: () =>
      request<{ runs: (Run & { kind: string })[]; plan: Plan | null }>(
        "workbench/summary/recent",
      ),
    refetchInterval: logs ? 10000 : 30000,
  });
  if (!q.data) return null;
  const { plan, runs } = q.data;
  return (
    <Collapse
      style={{ marginBottom: 12 }}
      items={[
        {
          key: "work",
          label: logs
            ? "工作台任务 · 最近 " + runs.length + " 条"
            : "智能选股计划 · " + (plan ? "交易日 " + plan.spec.at : "未启用"),
          children: logs ? (
            <Flex vertical gap={6}>
              {runs.map((r) => (
                <Flex key={r.id} align="center" gap={8} wrap>
                  <Tag>#{r.id}</Tag>
                  {r.day}
                  <a href={r.kind === "score" ? "#/watchlist" : "#/selection"}>
                    {r.kind === "score" ? "自选综合评分" : "智能选股"}
                  </a>
                  {r.scheduled ? "定时" : "手动"}
                  <Tag>{states[r.state]}</Tag>
                  {r.problem}
                  {["running", "queued"].includes(r.state) && (
                    <Button
                      size="small"
                      onClick={() =>
                        request("workbench/runs/" + r.id + "/cancel", "POST")
                          .then(() => q.refetch())
                          .catch((e) => message.error(e.message))
                      }
                    >
                      取消任务
                    </Button>
                  )}
                </Flex>
              ))}
            </Flex>
          ) : (
            <a href="#/selection">配置选股步骤、时间和发布方式</a>
          ),
        },
      ]}
    />
  );
}
