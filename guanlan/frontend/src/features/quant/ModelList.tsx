import { DeleteFailedRun } from "./DeleteFailedRun";
import { ModelEvaluations } from "./ModelEvaluations";
import { target } from "./targets";
import {
  VersionRanking,
  grade,
  type Rubric,
  type Preference,
  type Measures,
} from "./VersionRanking";
import { ModuleTabs } from "./ModuleTabs";
import {
  Alert,
  App,
  Button,
  Drawer,
  Flex,
  Select,
  Space,
  Table,
  Tag,
} from "antd";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { request } from "../../api";
import { poolLabel } from "./UniverseFields";
import { ModelEditor, modes, type Definition } from "./ModelEditor";
import { states, type Job } from "./Output";
import type { Dataset } from "./Datasets";

export type Run = Pick<Job, "id" | "state"> &
  Measures & {
    model_id?: number | null;
    can_delete?: boolean;
    preference?: Preference;
    target?: string;
    request: {
      params: {
        end: string;
        learning: Pick<
          Definition["params"]["learning"],
          "series" | "algorithm"
        > & {
          batch: Pick<
            Definition["params"]["learning"]["batch"],
            "mode" | "dataset_id"
          >;
        };
      };
    };
    active: boolean | null;
    completed?: number;
    total?: number;
    passed?: boolean;
    mae?: number;

    seconds?: number;
    evaluation_id?: string;
    fingerprint?: string;
    progress?: { done: number; total: number };
    created_at: string;
  };
type Catalog = { rubric: Rubric; items: Definition[]; runs: Run[] };
const value = (v?: number | null) => (v == null ? "—" : v.toFixed(4));
const name = (r: Run) => r.request.params.learning.series;
const mode = (r: Run) => r.request.params.learning.batch.mode;
const status = (r: Run) =>
  r.progress
    ? r.progress.done + "/" + r.progress.total
    : r.total
      ? r.completed + "/" + r.total
      : states[r.state];
const metrics = Object.entries({
  ic: "IC",
  pearson_ir: "ICIR",
  rank_ic: "Rank IC",
  icir: "Rank ICIR",
  positive: "正排名相关占比",
  mae: "MAE",
  accuracy: "准确率",
  top10: "前十胜率",
  auc: "AUC",
  brier: "Brier",
  multi_brier: "三类 Brier",
  hit_rate: "排名命中率",
  mae_skill: "误差改善",
  annual: "年化收益",
  annual_excess: "年化超额",
  drawdown: "最大回撤幅度",
  sharpe: "夏普比率",
  turnover: "日均单边换手",
  seconds: "耗时（秒）",
}).map(([dataIndex, title]) => ({
  dataIndex,
  title,
  align: "right" as const,
  render: (v?: number) =>
    v != null &&
    [
      "positive",
      "accuracy",
      "hit_rate",
      "mae_skill",
      "top10",
      "annual",
      "annual_excess",
      "drawdown",
      "turnover",
    ].includes(dataIndex)
      ? (100 * v).toFixed(2) + "%"
      : value(v),
}));
/** 训练版本保留冻结参数。只允许比较相同样本、分段及训练范围的已完成版本。 */
function Comparison({ runs }: { runs: Run[] }) {
  const [ids, set] = useState<number[]>([]);
  const first = runs.find((r) => r.id === ids[0]);
  const identity = (r: Run) =>
    JSON.stringify([
      r.fingerprint,
      r.evaluation_id,
      mode(r),
      r.request.params.learning.batch?.dataset_id,
      r.request.params.end,
    ]);
  return (
    <Flex vertical gap={14}>
      <Select
        mode="multiple"
        maxCount={4}
        placeholder="选择同数据集、同样本和同训练方式的版本，最多四个"
        value={ids}
        onChange={set}
        options={runs
          .filter((r) => r.completed)
          .map((r) => ({
            value: r.id,
            label:
              name(r) +
              " #" +
              r.id +
              " · " +
              r.request.params.learning.algorithm +
              " · " +
              target(r.target ?? "—"),
            disabled: !!first && identity(first) !== identity(r),
          }))}
      />
      <Table
        rowKey="id"
        scroll={{ x: 2650 }}
        dataSource={runs.filter((r) => ids.includes(r.id))}
        columns={[
          {
            title: "模型版本",
            fixed: "left",
            width: 145,
            render: (_, r) => name(r) + " #" + r.id,
          },
          {
            title: "算法",
            render: (_, r) => r.request.params.learning.algorithm,
          },
          { title: "得分 · 评级", render: (_, r) => grade(r.preference) },
          ...metrics.filter(
            (m) =>
              ![
                "auc",
                "brier",
                "multi_brier",
                "hit_rate",
                "mae_skill",
              ].includes(m.dataIndex) ||
              runs.some(
                (r) =>
                  ids.includes(r.id) &&
                  r[m.dataIndex as keyof Measures] != null,
              ),
          ),
        ]}
      />
    </Flex>
  );
}

/** 一行代表一个模型定义，历史版本与训练记录通过稳定名称关联。 */
export function ModelList({
  datasets,
  show,
}: {
  datasets: Dataset[];
  show: (id: number) => void;
}) {
  const [limit, changeLimit] = useState(20);
  const [view, setView] = useState("模型列表");
  const [editor, edit] = useState<{ item?: Definition }>();
  const [current, select] = useState<Definition>();
  const [busy, setBusy] = useState(false);
  const { message } = App.useApp();
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["quant", "definitions", limit],
    queryFn: () => request<Catalog>("quant/definitions?max_drawdown=" + limit),
    refetchInterval: (q) =>
      q.state.data?.runs.some((r) => ["queued", "running"].includes(r.state))
        ? 3000
        : 30000,
  });
  const runs = query.data?.runs ?? [];
  const versions = (item: Definition) =>
    runs.filter((r) => name(r) === item.name);
  const refresh = () => client.invalidateQueries({ queryKey: ["quant"] });
  async function action(url: string, training = false) {
    setBusy(true);
    try {
      if (url.endsWith("/replay")) {
        const checked = await request<{
          verified: boolean;
          predictions: number;
        }>("quant/" + url, "POST");
        if (!checked?.verified) throw new Error("未返回回放结果");
        message.success(
          "冻结输入回放一致 · " + checked.predictions + " 条样本外预测",
        );
        return;
      }
      await request("quant/" + url, "POST");
      await refresh();
      if (training) setView("训练记录");
      message.success(training ? "训练已入队" : "状态已更新");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const history = (rows: Run[]) => (
    <Table
      rowKey="id"
      size="small"
      scroll={{ x: 1220 }}
      dataSource={rows}
      columns={[
        {
          title: "训练任务",
          render: (_, r) => (
            <Button type="link" onClick={() => show(r.id)}>
              {name(r)} #{r.id}
            </Button>
          ),
        },
        {
          title: "数据集",
          render: (_, r) => "#" + r.request.params.learning.batch?.dataset_id,
        },
        {
          title: "算法",
          render: (_, r) => r.request.params.learning.algorithm,
        },
        { title: "预测目标", render: (_, r) => target(r.target ?? "—") },
        { title: "训练方式", render: (_, r) => modes[mode(r)] },
        { title: "截止", render: (_, r) => r.request.params.end },
        {
          title: "训练时间",
          render: (_, r) => new Date(r.created_at).toLocaleString("zh-CN"),
        },
        {
          title: "状态",
          render: (_, r) =>
            r.state !== "done" ? (
              states[r.state]
            ) : r.completed === 0 ? (
              "未生成模型"
            ) : r.active ? (
              <Tag color="green">已启用</Tag>
            ) : r.passed ? (
              "可启用"
            ) : (
              "未通过"
            ),
        },
        { title: "得分 · 评级", render: (_, r) => grade(r.preference) },
        { title: "完成 / 总组数", render: (_, r) => status(r) },
        {
          title: "操作",
          render: (_, r) => (
            <Space>
              <Button onClick={() => show(r.id)}>详情</Button>
              {r.state === "done" && r.passed && (
                <Button
                  disabled={busy}
                  onClick={() => action("models/" + r.id + "/replay")}
                >
                  回放验证
                </Button>
              )}
              {r.can_delete && (
                <DeleteFailedRun id={r.id} label={name(r) + " 训练记录"} />
              )}
              {r.state === "done" && r.passed && (
                <Button
                  disabled={busy}
                  onClick={() =>
                    action("models/" + r.id + "/release?enabled=" + !r.active)
                  }
                >
                  {r.active ? "停用" : "审核启用"}
                </Button>
              )}
              {["running", "queued"].includes(r.state) && (
                <Button
                  disabled={busy}
                  onClick={() => action("runs/" + r.id + "/cancel")}
                >
                  取消
                </Button>
              )}
            </Space>
          ),
        },
      ]}
    />
  );
  return (
    <Flex vertical gap={14}>
      <ModuleTabs
        labels={{
          模型列表: "模型列表",
          训练记录: "训练记录",
          模型评测: "模型评测",
          版本优选: "版本优选",
          模型对比: "模型对比",
        }}
        active={view}
        onChange={setView}
        actions={
          <Space>
            <Button onClick={() => refresh()}>刷新</Button>
            <Button type="primary" onClick={() => edit({})}>
              新建模型
            </Button>
          </Space>
        }
      >
        {query.error && <Alert type="error" message="读取模型失败" />}
        {view === "模型评测" ? (
          <ModelEvaluations runs={runs} loading={query.isLoading} show={show} />
        ) : view === "版本优选" ? (
          <VersionRanking
            runs={runs}
            rubric={query.data?.rubric ?? []}
            limit={limit}
            changeLimit={changeLimit}
            show={show}
            busy={busy || query.isFetching || query.isError}
            loading={query.isLoading}
            enable={(id) => action("models/" + id + "/release?enabled=true")}
          />
        ) : view === "模型对比" ? (
          <Comparison runs={runs} />
        ) : view === "训练记录" ? (
          history(runs)
        ) : (
          <Table
            rowKey="name"
            size="small"
            loading={query.isLoading}
            scroll={{ x: 1000 }}
            dataSource={query.data?.items ?? []}
            columns={[
              {
                title: "模型名称",
                render: (_, r) => (
                  <Button type="link" onClick={() => select(r)}>
                    {r.name}
                  </Button>
                ),
              },
              {
                title: "数据集版本",
                render: (_, r) => {
                  const id = r.params.learning.batch.dataset_id;
                  return (
                    (datasets.find((d) => d.id === id)?.name ?? "") + " #" + id
                  );
                },
              },
              { title: "算法", render: (_, r) => r.params.learning.algorithm },
              {
                title: "训练方式",
                render: (_, r) => modes[r.params.learning.batch.mode],
              },
              {
                title: "数据集范围",
                render: (_, r) =>
                  poolLabel(
                    datasets.find(
                      (d) => d.id === r.params.learning.batch.dataset_id,
                    )?.body.pool,
                  ),
              },
              {
                title: "训练频率",
                render: (_, r) =>
                  r.interval_days
                    ? "每 " + r.interval_days + " 个交易日"
                    : "手动",
              },
              {
                title: "最近训练",
                render: (_, r) => {
                  const last = versions(r)[0];
                  return last
                    ? states[last.state] + " · " + status(last)
                    : "尚未训练";
                },
              },
              {
                title: "最近 Rank IC / MAE",
                render: (_, r) => {
                  const last = versions(r).find((v) => v.completed);
                  return last
                    ? value(last.rank_ic) + " / " + value(last.mae)
                    : "—";
                },
              },
              {
                title: "启用版本",
                render: (_, r) => {
                  const active = versions(r).find((v) => v.active);
                  return active ? "#" + active.id : "—";
                },
              },
              {
                title: "操作",
                render: (_, r) => (
                  <Space>
                    <Button onClick={() => select(r)}>详情</Button>
                    <Button onClick={() => edit({ item: r })}>编辑</Button>
                    <Button
                      disabled={busy}
                      onClick={() =>
                        action(
                          "definitions/" +
                            encodeURIComponent(r.name) +
                            "/train",
                          true,
                        )
                      }
                    >
                      训练
                    </Button>
                  </Space>
                ),
              },
            ]}
          />
        )}
      </ModuleTabs>
      <Drawer
        destroyOnHidden
        width="min(930px,96vw)"
        open={!!editor}
        title={editor?.item ? "编辑模型" : "新建模型"}
        onClose={() => edit(undefined)}
      >
        {editor && (
          <ModelEditor
            datasets={datasets}
            item={editor.item}
            onSaved={(job) => {
              edit(undefined);
              refresh();
              if (job) setView("训练记录");
            }}
          />
        )}
      </Drawer>
      <Drawer
        width="min(1080px,96vw)"
        open={!!current}
        title={current?.name + " · 版本记录"}
        onClose={() => select(undefined)}
      >
        {current && (
          <Flex vertical gap={14}>
            <span>{current.params.learning.batch.description}</span>
            {history(versions(current))}
          </Flex>
        )}
      </Drawer>
    </Flex>
  );
}

export type GroupReport = {
  key: string;
  state: string;
  reason?: string;
  samples: number;
  accuracy: number;
  mae: number;
  rmse: number;
};
/** 补训总是创建新版本，不直接替换当前已启用的版本。 */
export function GroupTable({
  groups,
  id,
}: {
  groups: GroupReport[];
  id: number;
}) {
  const [busy, setBusy] = useState(false);
  const { message } = App.useApp();
  const client = useQueryClient();
  const failed = groups.filter((r) => r.state !== "完成").map((r) => r.key);
  async function retry(keys: string[]) {
    setBusy(true);
    try {
      const res = await request<{ id: number }>(
        "quant/runs/" + id + "/retry",
        "POST",
        keys,
      );
      message.success("补训已提交 #" + res?.id);
      client.invalidateQueries({ queryKey: ["quant"] });
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Flex vertical gap={10}>
      {failed.length > 0 && (
        <Button disabled={busy} onClick={() => retry(failed)}>
          重试失败或跳过的组（{failed.length}）
        </Button>
      )}
      <Table
        size="small"
        rowKey="key"
        dataSource={groups}
        columns={[
          { title: "证券 / 行业", dataIndex: "key" },
          { title: "样本数", dataIndex: "samples" },
          { title: "准确率", dataIndex: "accuracy", render: value },
          { title: "MAE", dataIndex: "mae", render: value },
          { title: "RMSE", dataIndex: "rmse", render: value },
          {
            title: "状态",
            render: (_, r) => r.state + (r.reason ? " · " + r.reason : ""),
          },
          {
            title: "操作",
            render: (_, r) => (
              <Button disabled={busy} onClick={() => retry([r.key])}>
                重新训练
              </Button>
            ),
          },
        ]}
      />
    </Flex>
  );
}
