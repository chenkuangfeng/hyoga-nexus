import { DeleteFailedRun } from "./DeleteFailedRun";
import { App, Button, Table, Tag, Space } from "antd";
import { request } from "../../api";
import { poolLabel } from "./UniverseFields";
import { states, type Job } from "./Output";
import { types } from "./Experiment";
/** 各类实验共用任务列表。过滤和翻页仅作用于当前列表。 */
export function JobList({
  jobs,
  setSelected,
  refresh,
}: {
  jobs: Job[];
  setSelected: (id: number) => void;
  refresh: () => void;
}) {
  const { message } = App.useApp();
  return (
    <Table<Job>
      rowKey="id"
      size="small"
      pagination={{ pageSize: 12 }}
      scroll={{ x: 650 }}
      dataSource={jobs}
      columns={[
        {
          title: "任务",
          filters: Object.entries(types)
            .filter(([key]) => jobs.some((j) => j.request.params.kind === key))
            .map(([value, text]) => ({ text, value })),
          onFilter: (v, x) => x.request.params.kind === v,
          render: (_, x) => (
            <Button type="link" onClick={() => setSelected(x.id)}>
              #{x.id} {types[x.request.params.kind]}
            </Button>
          ),
        },
        {
          title: "研究对象",
          render: (_, x) => {
            const p = x.request.params;
            if (p.set_id) return "因子组合 #" + p.set_id;
            if (p.recipe) return p.recipe.name + " #" + p.recipe_id;
            return p.kind === "market"
              ? p.learning?.series
              : (p.symbol ??
                  (p.version
                    ? "#" + p.version
                    : p.kind === "factor"
                      ? p.factor
                      : types[p.kind]));
          },
        },
        {
          title: "范围",
          render: (_, x) =>
            [
              x.request.pool && poolLabel(x.request.pool),
              x.request.params.event_factor ||
              x.request.params.factor?.startsWith("dragon.")
                ? x.request.params.event_market
                : x.request.rules?.include_bj
                  ? "沪深京"
                  : "沪深",
            ]
              .filter(Boolean)
              .join(" · "),
        },
        {
          title: "截至",
          render: (_, x) =>
            x.request.params.end + " · " + x.request.params.days + " 日",
        },
        {
          title: "状态",
          filters: Object.entries(states).map(([value, text]) => ({
            text,
            value,
          })),
          onFilter: (value, x) => x.state === value,
          render: (_, x) => (
            <Tag
              color={
                x.error ? "warning" : x.state === "done" ? "success" : "default"
              }
            >
              {states[x.state]}
            </Tag>
          ),
        },
        {
          title: "操作",
          render: (_, x) =>
            ["queued", "running"].includes(x.state) ? (
              <Button
                onClick={() =>
                  request("quant/runs/" + x.id + "/cancel", "POST")
                    .then(() => refresh())
                    .catch((e) => message.error(e.message))
                }
              >
                取消
              </Button>
            ) : (
              <Space>
                <Button onClick={() => setSelected(x.id)}>查看</Button>
                {x.can_delete && (
                  <DeleteFailedRun
                    id={x.id}
                    label={types[x.request.params.kind] + "记录"}
                  />
                )}
              </Space>
            ),
        },
      ]}
    />
  );
}
