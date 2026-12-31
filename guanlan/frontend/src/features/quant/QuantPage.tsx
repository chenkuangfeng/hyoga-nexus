import { SetList, SetHistory } from "./FactorSets";
import { FactorStudy } from "./FactorStudy";
import { ModelList } from "./ModelList";
import type { FactorInfo } from "./FactorLabels";
import { SampleReport } from "./SampleReport";
import { Library, Editor, type Recipe } from "./Recipes";
import { StrategyRun } from "./StrategyRun";
import { modules as headings } from "./modules";
import { FactorDirectory, type Check } from "./FactorDirectory";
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
  Select,
  Drawer,
  Segmented,
} from "antd";
import { request } from "../../api";
import { Experiment, types, type Kind, type Plan } from "./Experiment";
import { Scenes, type Model, type Scene } from "./Signals";

import { Output, type Job, type Result } from "./Output";
import { JobList } from "./JobList";
import { DatasetList, type Dataset } from "./Datasets";
import { CustomFeature } from "./CustomFeature";

const views: Record<string, Record<string, string>> = {
  factors: { factors: "因子目录", sets: "因子组合", lab: "分析记录" },
  models: { models: "模型版本", training: "训练任务", plans: "训练方案" },
  strategies: { strategies: "策略版本", search: "参数优化" },
  signals: {
    signals: "历史信号",
    subscriptions: "策略订阅",
    scenes: "模型订阅",
  },
};
const kinds: Record<string, Kind[]> = {
  factors: ["factor", "study", "diagnostic", "mine", "monitor"],
  models: ["market", "personal"],
  strategies: ["search"],
  backtests: ["strategy", "portfolio", "replay", "optimize"],
  signals: ["pick", "signal"],
};
const actions: Record<string, string> = {
  lab: "新建实验",
  models: "新建训练",
  training: "新建训练",
  plans: "新建方案",
  strategies: "新建策略",
  search: "新建优化",
  datasets: "新建数据集",
  factors: "新建因子",
  sets: "新建组合",
  backtests: "新建回测",
  signals: "新建信号",
};
type Panel = {
  title: string;
  mode: "form" | "report" | "compare" | "sample" | "history" | "dataset";
  draft?: Partial<Recipe["body"]>;
  features?: string[];
  id?: number;
  recipe?: Recipe;
  dataset?: Dataset;
  plan?: Plan;
  factor?: FactorInfo;
};
/** 一个路由对应一类研究资源。抽屉只持有所选版本，关闭时丢弃未保存表单。 */
export function QuantPage({ page = "home" }: { page?: string }) {
  const [view, setView] = useState(page);
  const [revision, setRevision] = useState(0);
  const [panel, open] = useState<Panel>();
  const selected = panel?.id;
  const [kind, setKind] = useState<Kind>("market");
  const close = () => open(undefined);
  const show = (id: number) =>
    open({ mode: "report", title: "研究结果 #" + id, id });
  function form(source: Partial<Panel> = {}) {
    setKind(view === "plans" ? "market" : (kinds[page]?.[0] ?? "market"));
    open({ mode: "form", title: actions[view], ...source });
  }
  const { message } = App.useApp();
  const dir = useQuery({
    queryKey: ["quant"],
    queryFn: () =>
      request<{
        jobs: Job[];
        checks?: Record<string, Check>;
        recipes?: Recipe[];
        models: Model[];
        base: string[];
        plans: Plan[];
        scenes: Scene[];
        factors: Record<string, FactorInfo>;
        datasets?: Dataset[];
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
      message.success("已提交任务 #" + x?.id);
      close();
      setView(
        page === "models"
          ? "training"
          : page === "factors"
            ? "lab"
            : page === "strategies"
              ? "search"
              : page,
      );
      setRevision((n) => n + 1);
      dir.refetch();
    },
    onError: (e) => message.error(e.message),
  });
  const all = Object.entries(dir.data?.factors ?? {}).map(([id, x]) => ({
    id,
    ...x,
  }));
  const rows = dir.data?.recipes ?? [];

  const refresh = () => {
    close();
    dir.refetch();
    if (page === "models") setView("plans");
    setRevision((n) => n + 1);
  };
  const data = dir.data;
  if (!data)
    return dir.error ? (
      <Alert
        type="error"
        message="研究记录读取失败"
        action={<Button onClick={() => dir.refetch()}>重试</Button>}
      />
    ) : (
      <Card loading />
    );
  const jobs = data.jobs.filter(
    (j) => page === "home" || kinds[page]?.includes(j.request.params.kind),
  );
  const sample = page === "factors" ? "历史样本分析" : "历史样本回放";
  const compare = page === "models" ? "预测评估" : "回测对比";
  function analyze(features: string[], recipe?: Recipe) {
    setView("lab");
    setKind(
      features.length > 12
        ? "diagnostic"
        : recipe
          ? "mine"
          : features.length === 1
            ? "factor"
            : "study",
    );
    open({
      mode: "form",
      features,
      recipe,
      title: recipe ? "分析 · " + recipe.name + " #" + recipe.id : "分析因子",
    });
  }
  const options =
    panel?.features?.length && panel.features.length > 12
      ? ["diagnostic" as Kind]
      : panel?.recipe && view === "lab"
        ? kinds.factors.filter((k) => k !== "factor")
        : panel?.features?.[0]?.startsWith("dragon.")
          ? ["factor" as Kind]
          : (kinds[page] ?? []);
  const run = {
    pending: submit.isPending,
    submit: (v: object) => submit.mutate(v),
  };
  const keys = Object.keys(data.factors);
  return (
    <Card size="small" title={headings[page]}>
      <Flex vertical gap={14}>
        <Flex gap={10} wrap align="center" justify="space-between">
          {views[page] ? (
            <Segmented
              value={view}
              onChange={setView}
              options={Object.entries(views[page]).map(([value, label]) => ({
                value,
                label,
              }))}
            />
          ) : (
            <span>
              共{" "}
              {page === "datasets" ? (data.datasets?.length ?? 0) : jobs.length}{" "}
              条记录
            </span>
          )}
          <Space wrap>
            <Button onClick={() => dir.refetch()} loading={dir.isFetching}>
              刷新
            </Button>
            {["lab", "backtests"].includes(view) && (
              <Button onClick={() => open({ mode: "sample", title: sample })}>
                {sample}
              </Button>
            )}
            {["models", "backtests"].includes(page) && (
              <Button onClick={() => open({ mode: "compare", title: compare })}>
                {compare}
              </Button>
            )}
            {actions[view] && (
              <Button type="primary" onClick={() => form()}>
                {actions[view]}
              </Button>
            )}
          </Space>
        </Flex>
        {dir.error && (
          <Alert type="error" message="刷新失败，当前显示上次读取的记录" />
        )}
        {view === "datasets" ? (
          <DatasetList
            items={data.datasets ?? []}
            edit={(dataset) =>
              form({ dataset, title: "编辑数据集 · 保存为新版本" })
            }
          />
        ) : view === "plans" ? (
          <Table
            rowKey="name"
            dataSource={data.plans}
            columns={[
              { title: "训练方案", dataIndex: "name" },
              {
                title: "训练间隔",
                render: (_, x) =>
                  x.interval_days ? x.interval_days + " 天" : "手动",
              },
              { title: "下次运行", dataIndex: "next_run" },
              {
                title: "操作",
                render: (_, plan) => (
                  <Button onClick={() => form({ plan, title: "编辑方案" })}>
                    编辑
                  </Button>
                ),
              },
            ]}
          />
        ) : view === "models" ? (
          <ModelList
            models={data.models}
            show={show}
            refresh={() => dir.refetch()}
          />
        ) : view === "factors" ? (
          <FactorDirectory
            items={all}
            show={show}
            checks={data.checks}
            analyze={analyze}
            create={(features) => {
              setView("sets");
              form({ draft: { features }, title: "新建组合" });
            }}
            dataset={(features) => {
              setKind("market");
              open({ mode: "dataset", title: "新建数据集", features });
            }}
            edit={(factor) =>
              form({ factor, title: "编辑因子 · 另存为新编号" })
            }
          />
        ) : view === "sets" ? (
          <SetList
            rows={rows}
            factors={data.factors}
            edit={(draft, recipe) =>
              form({
                draft,
                recipe,
                title: recipe ? "编辑组合 · 保存为新版本" : "从模板新建组合",
              })
            }
            analyze={(r) => analyze(r.body.features, r)}
            event={(k) => analyze([k])}
            history={(recipe) =>
              open({
                mode: "history",
                title: recipe.name + " #" + recipe.id + " · 分析记录",
                recipe,
              })
            }
          />
        ) : view === "strategies" || view === "subscriptions" ? (
          <Library
            rows={rows}
            subscription={view === "subscriptions"}
            edit={(recipe) =>
              form({ recipe, title: "编辑策略 · 保存为新版本" })
            }
            refresh={() => dir.refetch()}
          />
        ) : view === "scenes" ? (
          <Scenes
            items={data.scenes}
            models={data.models}
            refresh={() => dir.refetch()}
          />
        ) : (
          <JobList
            key={view + revision}
            jobs={jobs}
            setSelected={show}
            refresh={() => dir.refetch()}
          />
        )}
      </Flex>
      <Drawer
        width={
          view === "factors" && panel?.mode === "form"
            ? 560
            : "min(1100px, 96vw)"
        }
        title={panel?.title}
        open={!!panel}
        destroyOnHidden
        onClose={close}
      >
        {panel?.mode === "history" && panel.recipe ? (
          <SetHistory version={panel.recipe.id} show={show} />
        ) : panel?.mode === "dataset" ? (
          <Experiment
            dataset
            datasets={data.datasets}
            kind="market"
            models={data.models}
            plans={data.plans}
            base={panel.features ?? []}
            keys={keys}
            factor="ROC20"
            initial={{}}
            {...run}
            refresh={refresh}
          />
        ) : panel?.mode === "report" ? (
          <Card loading={result.isLoading}>
            {result.error && <Alert type="error" message="报告读取失败" />}
            {result.data && (
              <>
                <Output job={result.data} />
                <details>
                  <summary>查看冻结配置</summary>
                  <pre style={{ whiteSpace: "pre-wrap" }}>
                    {JSON.stringify(result.data.request, null, 2)}
                  </pre>
                </details>
              </>
            )}
          </Card>
        ) : panel?.mode === "sample" ? (
          <SampleReport lab={page === "factors"} />
        ) : panel?.mode === "compare" ? (
          <Compare
            jobs={data.jobs.filter(
              (j) =>
                j.state === "done" &&
                (options.includes(j.request.params.kind) ||
                  (page === "backtests" && j.request.params.kind === "search")),
            )}
          />
        ) : !panel ? null : view === "factors" ? (
          <CustomFeature standalone initial={panel.factor} add={refresh} />
        ) : view === "sets" || view === "strategies" ? (
          <Editor
            draft={panel.draft}
            recipe={panel.recipe}
            keys={keys}
            sets={view === "sets"}
            models={data.models}
            refresh={refresh}
          />
        ) : (
          <Flex vertical gap={16}>
            {options.length > 1 && view !== "plans" && (
              <Space>
                研究方式
                <Select
                  aria-label="研究方式"
                  style={{ width: 225 }}
                  value={kind}
                  onChange={setKind}
                  options={options.map((value) => ({
                    value,
                    label: types[value],
                  }))}
                />
              </Space>
            )}
            {kind === "strategy" || kind === "pick" || kind === "search" ? (
              <StrategyRun
                key={kind}
                page={kind === "strategy" ? "newtest" : kind}
                rows={rows}
                {...run}
              />
            ) : ["study", "diagnostic", "mine", "monitor"].includes(kind) ? (
              <FactorStudy
                features={panel.features}
                version={panel.recipe?.id}
                key={kind}
                page={kind}
                {...run}
              />
            ) : (
              <Experiment
                key={kind}
                datasets={data.datasets}
                dataset={page === "datasets"}
                kind={kind}
                models={data.models}
                plans={data.plans}
                plan={panel.plan}
                base={data.base}
                keys={keys}
                factor={panel.features?.[0] ?? "ROC20"}
                initial={panel.dataset?.body ?? panel.plan?.params ?? {}}
                {...run}
                refresh={refresh}
              />
            )}
          </Flex>
        )}
      </Drawer>
    </Card>
  );
}
