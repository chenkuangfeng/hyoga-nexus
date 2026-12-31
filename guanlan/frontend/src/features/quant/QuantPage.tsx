import { Library, Editor, type Recipe } from "./Recipes";
import { StrategyRun } from "./StrategyRun";
import { modules as headings } from "./modules";
import { FactorDirectory } from "./FactorDirectory";
import { Compare } from "./Compare";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Card,
  Flex,
  Space,
  Table,
  Tabs,
  Tag,
  Steps,
  Statistic,
} from "antd";
import { request } from "../../api";
import { Experiment, types, type Kind, type Plan } from "./Experiment";
import { Scenes, series, target, type Model, type Scene } from "./Signals";
type Factor = { group: string; formula: string };
import { Output, states, type Job, type Result } from "./Output";
/** 仅提交本地后台实验，选取历史任务可查看原参数与结果。 */
export function QuantPage({ page = "home" }: { page?: string }) {
  const preset: Record<string, Kind> = {
    newtest: "strategy",
    pick: "pick",
    search: "search",
    evaluation: "market",
    backtests: "portfolio",
    training: "market",
    models: "market",
    signals: "signal",
  };
  const [selected, setSelected] = useState<number>();

  const [copy] = useState<Partial<Job["request"]["params"]>>(() => {
    if (page !== "home") return {};
    try {
      const saved = sessionStorage.getItem("gl.quant.copy");
      sessionStorage.removeItem("gl.quant.copy");
      return saved ? JSON.parse(saved) : {};
    } catch {
      return {};
    }
  });
  const [kind, setKind] = useState<Kind>(copy.kind ?? preset[page] ?? "factor");
  const [factor, setFactor] = useState(copy.factor ?? "ROC20");
  const [tab, setTab] = useState(
    page === "factors" ? "lib" : page === "models" ? "models" : "run",
  );
  const { message } = App.useApp();
  const dir = useQuery({
    queryKey: ["quant"],
    queryFn: () =>
      request<{
        jobs: Job[];
        recipes?: Recipe[];
        models: Model[];
        base: string[];
        plans: Plan[];
        scenes: Scene[];
        factors: Record<string, Factor>;
      }>("quant"),
    refetchInterval: (q) =>
      q.state.data?.jobs.some((x) => ["running", "queued"].includes(x.state))
        ? 5000
        : 30000,
  });
  const job = dir.data?.jobs.find((j) => j.id === selected);
  const result = useQuery({
    queryKey: ["quant", selected, job?.state],
    enabled: !!selected,
    queryFn: () => request<Job & { result: Result }>("quant/runs/" + selected),
  });
  const submit = useMutation({
    mutationFn: (values: object) =>
      request<{ id: number }>("quant/runs", "POST", {
        ...values,
        kind,
      }),
    onSuccess: (x) => {
      setSelected(x?.id);
      dir.refetch();
    },
    onError: (e) => message.error(e.message),
  });
  const release = useMutation({
    mutationFn: (x: Model) =>
      request("quant/models/" + x.id + "/release?enabled=" + !x.active, "POST"),
    onSuccess: () => {
      dir.refetch();
      message.success("模型状态已更新");
    },
    onError: (e) => message.error(e.message),
  });
  const all = Object.entries(dir.data?.factors ?? {}).map(([id, x]) => ({
    id,
    ...x,
  }));
  const rows = dir.data?.recipes ?? [];
  const refresh = () => {
    dir.refetch();
  };
  const filtering = (j: Job) => {
    const type = j.request.params.kind;
    const test = [
      "strategy",
      "search",
      "portfolio",
      "replay",
      "optimize",
    ].includes(type);
    if (page === "reports" || page === "compare")
      return test && j.state === "done";
    if (page === "tasks") return test;
    if (page === "evaluation") return type === "market" || type === "personal";
    if (page === "records") return type === "signal" || type === "pick";
    if (page === "running") return ["running", "queued"].includes(j.state);
    return (
      ["home", "recent"].includes(page) || type === kind || j.id === selected
    );
  };
  return (
    <Flex vertical gap={12}>
      <Card
        size="small"
        title={headings[page]}
        extra={<Button onClick={() => dir.refetch()}>刷新</Button>}
      >
        {(dir.error || result.error) && (
          <Alert type="error" message="研究记录读取失败" />
        )}
        {page === "home" && (
          <Flex vertical gap={20} style={{ marginBottom: 20 }}>
            <Flex justify="space-around" wrap gap={20}>
              <Statistic title="训练方案" value={dir.data?.plans.length ?? 0} />
              <Statistic
                title="已启用模型"
                value={dir.data?.models.filter((m) => m.active).length ?? 0}
              />
              <Statistic
                title="运行中 / 排队"
                value={
                  dir.data?.jobs.filter((x) =>
                    ["queued", "running"].includes(x.state),
                  ).length ?? 0
                }
              />
              <Statistic
                title="订阅场景"
                value={dir.data?.scenes.length ?? 0}
              />
            </Flex>
            <Steps
              current={-1}
              size="small"
              items={Object.entries({
                lab: "检验因子",
                training: "训练模型（可选）",
                editor: "创建策略",
                newtest: "策略回测",
                models: "审核模型（可选）",
                pick: "策略选股",
                scenes: "订阅场景",
              }).map(([key, t]) => ({
                title: <a href={"#/quant/" + key}>{t}</a>,
              }))}
            />
            <strong>{copy.kind ? "复制实验" : "最近实验"}</strong>
          </Flex>
        )}
        {!dir.data ? null : page === "editor" || page === "sets" ? (
          <Editor
            rows={rows}
            keys={Object.keys(dir.data.factors)}
            sets={page === "sets"}
            models={dir.data.models}
            refresh={refresh}
          />
        ) : page === "strategies" ? (
          <Library rows={rows} refresh={refresh} />
        ) : page === "scenes" ? (
          <Flex vertical gap={18}>
            <strong>策略定时选股</strong>
            <Library rows={rows} refresh={refresh} subscription />
            <strong>模型场景订阅</strong>
            <Scenes
              items={dir.data?.scenes ?? []}
              models={dir.data?.models ?? []}
              refresh={() => dir.refetch()}
            />
          </Flex>
        ) : tab === "models" ? (
          <Flex vertical gap={12}>
            <Alert message="同系列仅启用一个版本。更换父模型会停用其个股模型。其他系列独立运行。" />
            <Table<Model>
              rowKey="id"
              size="small"
              scroll={{ x: 880 }}
              dataSource={dir.data?.models}
              columns={[
                { title: "版本", render: (_, x) => "#" + x.id },
                {
                  title: "系列 / 证券",
                  render: (_, x) => series(x.scope),
                },
                {
                  title: "学习器",
                  render: (_, x) => x.learning?.algorithm ?? "LightGBM",
                },
                {
                  title: "周期",
                  render: (_, x) => "T+" + (x.learning?.horizon ?? 5),
                },
                {
                  title: "标签",
                  render: (_, x) => target(x.learning?.target ?? "excess"),
                },
                {
                  title: "特征数",
                  render: (_, x) => x.learning?.features.length ?? 20,
                },
                { title: "训练数据截至", dataIndex: "through" },
                {
                  title: "状态",
                  render: (_, x) => (x.active ? "已启用" : "未启用"),
                },
                {
                  title: "操作",
                  render: (_, x) => (
                    <Space>
                      <Button
                        onClick={() => {
                          setSelected(x.id);
                          setTab("run");
                        }}
                      >
                        报告
                      </Button>
                      <Button
                        disabled={release.isPending}
                        onClick={() => release.mutate(x)}
                      >
                        {x.active ? "停用" : "审核启用"}
                      </Button>
                    </Space>
                  ),
                },
              ]}
            />
          </Flex>
        ) : tab === "lib" ? (
          <FactorDirectory
            items={all}
            study={(key) => {
              setKind("factor");
              setFactor(key);
              setTab("run");
            }}
          />
        ) : (
          <Flex vertical gap={12}>
            {page === "models" && (
              <Button onClick={() => setTab("models")}>返回模型列表</Button>
            )}
            {page === "factors" && (
              <Button onClick={() => setTab("lib")}>返回因子库</Button>
            )}
            {dir.data &&
              (page !== "home" || copy.kind) &&
              [
                "home",
                "training",
                "signals",
                "backtests",
                "lab",
                "factors",
              ].includes(page) && (
                <>
                  <Tabs
                    activeKey={kind}
                    onChange={(v) => setKind(v as Kind)}
                    items={Object.entries(types)
                      .filter(
                        ([k]) =>
                          (page === "home" &&
                            !["strategy", "pick", "search"].includes(k)) ||
                          (
                            {
                              training: ["market", "personal"],
                              signals: ["signal"],
                              backtests: ["portfolio", "replay", "optimize"],

                              lab: ["factor"],
                              factors: ["factor"],
                            } as Record<string, string[]>
                          )[page]?.includes(k),
                      )
                      .map(([key, label]) => ({ key, label }))}
                  />
                  <Experiment
                    key={kind + factor}
                    kind={kind}
                    models={dir.data.models}
                    plans={dir.data.plans}
                    base={dir.data.base}
                    keys={Object.keys(dir.data.factors)}
                    factor={factor}
                    initial={copy.kind === kind ? copy : {}}
                    pending={submit.isPending}
                    submit={(v) => submit.mutate(v)}
                    refresh={() => dir.refetch()}
                  />
                </>
              )}
            {["newtest", "pick", "search"].includes(page) && (
              <StrategyRun
                page={page}
                rows={rows}
                submit={(v) => submit.mutate(v)}
                pending={submit.isPending}
              />
            )}
            {["compare", "evaluation", "recent"].includes(page) && (
              <Compare jobs={dir.data.jobs.filter(filtering)} />
            )}
            <Table<Job>
              rowKey="id"
              size="small"
              loading={dir.isLoading}
              pagination={{ pageSize: 5 }}
              scroll={{ x: 650 }}
              dataSource={dir.data.jobs.filter(filtering)}
              columns={[
                {
                  title: "任务",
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
                    if (p.recipe) return p.recipe.name + " #" + p.recipe_id;
                    return p.kind === "market"
                      ? p.learning.series
                      : (p.symbol ??
                          (p.version
                            ? "#" + p.version
                            : p.kind === "factor"
                              ? p.factor
                              : "双策略"));
                  },
                },
                {
                  title: "范围",
                  render: (_, x) =>
                    x.request.rules.include_bj ? "沪深京" : "沪深",
                },
                {
                  title: "截至",
                  render: (_, x) =>
                    x.request.params.end +
                    " · " +
                    x.request.params.days +
                    " 日",
                },
                {
                  title: "状态",
                  render: (_, x) => (
                    <Tag
                      color={
                        x.error
                          ? "warning"
                          : x.state === "done"
                            ? "success"
                            : "default"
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
                            .then(() => dir.refetch())
                            .catch((e) => message.error(e.message))
                        }
                      >
                        取消
                      </Button>
                    ) : (
                      <Button onClick={() => setSelected(x.id)}>查看</Button>
                    ),
                },
              ]}
            />
          </Flex>
        )}
      </Card>
      {tab === "run" && selected && (
        <Card title={"研究结果 #" + selected} loading={result.isLoading}>
          {result.data && <Output job={result.data} />}
          {result.data && (
            <details>
              <summary>查看冻结配置</summary>
              <pre style={{ whiteSpace: "pre-wrap" }}>
                {JSON.stringify(result.data.request, null, 2)}
              </pre>
            </details>
          )}
        </Card>
      )}
    </Flex>
  );
}
