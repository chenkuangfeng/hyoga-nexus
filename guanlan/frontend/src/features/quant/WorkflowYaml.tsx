import { loss, knownTarget, options, type TargetSpec } from "./targets";
import type { Dataset } from "./Datasets";
import { Alert, Button, Drawer, Input, Space, type FormInstance } from "antd";
import { useState } from "react";
import { parse, stringify } from "yaml";

type Values = {
  days: number;
  end?: string;
  rules: { amount: number; include_bj: boolean; limit: number };
  learning: TargetSpec & {
    series: string;
    max_age: number;
    algorithm: string;
    features: string[];
    transform: string;
    missing: string;
    target: string;
    horizon: number;
    alpha: number;
    trees: number;
    depth: number;
    learning_rate: number;
    num_leaves: number;
    train_pct: number;
    folds: number;
    segments?: Record<string, string[]>;
  };
};

/** 使用 Qlib workflow 的 task 配置树。观澜处理器只映射本地注册的字段。 */
function workflow(v: Values) {
  const m = v.learning;
  return {
    experiment_name: m.series,
    max_age_days: m.max_age,
    task: {
      dataset: {
        class: "DatasetH",
        kwargs: {
          handler: {
            class: "GuanlanHandler",
            kwargs: {
              instruments: v.rules.include_bj ? "SH,SZ,BJ" : "SH,SZ",
              amount_min: v.rules.amount,
              history_days: v.days,
              end_time: v.end || null,
              feature: m.features,
              transform: m.transform ?? "原始",
              missing: m.missing ?? "剔除",
              label: { target: m.target, horizon: m.horizon, ...options(m) },
            },
          },
          segments: m.segments ?? {
            rolling: { train_pct: m.train_pct, folds: m.folds },
          },
        },
      },
      model:
        m.algorithm === "Ridge"
          ? { class: "Ridge", kwargs: { alpha: m.alpha } }
          : {
              class: m.algorithm === "LightGBM" ? "LGBModel" : m.algorithm,
              kwargs: {
                loss: loss(m.target),
                num_boost_round: m.trees,
                max_depth: m.depth,
                learning_rate: m.learning_rate,
                ...(m.algorithm === "LightGBM"
                  ? { num_leaves: m.num_leaves }
                  : {}),
              },
            },
      record: [
        { class: "SignalRecord" },
        { class: "SigAnaRecord", kwargs: { topk: v.rules.limit } },
      ],
    },
  };
}

/** 只接受可无损往返的本地子集，拒绝外部模块、模板和未识别选项。 */
function decode(text: string, keys: string[]): Values {
  const raw = parse(text, { schema: "core", maxAliasCount: 0 }) as ReturnType<
    typeof workflow
  >;
  const { dataset, model, record } = raw.task;
  const h = dataset.kwargs.handler.kwargs;
  const s = dataset.kwargs.segments;
  const rolling =
    "rolling" in s && !Array.isArray(s.rolling) ? s.rolling : null;
  const m = model.kwargs as Partial<
    Record<
      | "alpha"
      | "num_boost_round"
      | "max_depth"
      | "learning_rate"
      | "num_leaves",
      number
    >
  >;
  const values: Values = {
    days: h.history_days,
    end: h.end_time ?? undefined,
    rules: {
      amount: h.amount_min,
      include_bj: h.instruments === "SH,SZ,BJ",
      limit: record[1].kwargs!.topk,
    },
    learning: {
      series: raw.experiment_name,
      max_age: raw.max_age_days,
      features: h.feature,
      transform: h.transform,
      missing: h.missing,
      ...options(h.label),
      target: h.label.target,
      horizon: h.label.horizon,
      algorithm: ["Ridge", "CatBoost", "XGBoost"].includes(model.class)
        ? model.class
        : "LightGBM",
      trees: m.num_boost_round ?? 48,
      depth: m.max_depth ?? 4,
      learning_rate: m.learning_rate ?? 0.1,
      num_leaves: m.num_leaves ?? 31,
      alpha: m.alpha ?? 1,
      train_pct: rolling?.train_pct ?? 50,
      folds: rolling?.folds ?? 3,
      segments: rolling ? undefined : (s as Record<string, string[]>),
    },
  };
  const canonical = (obj: unknown) => stringify(obj, { sortMapEntries: true });
  if (
    canonical(workflow(values)) !== canonical(raw) ||
    !["原始", "MAD", "标准化", "行业中性", "市值中性"].includes(h.transform) ||
    !["剔除", "截面中位数"].includes(h.missing) ||
    !Array.isArray(h.feature) ||
    !h.feature.length ||
    h.feature.some((k) => !keys.includes(k) || k.startsWith("dragon.")) ||
    !knownTarget(h.label.target) ||
    (model.class === "Ridge" && loss(h.label.target) !== "mse")
  )
    throw Error();
  return values;
}

type Portfolio = {
  version: number;
  rules: { limit: number };
  n_drop: number;
  account: number;
  cost: number;
  close_cost: number;
  stop: number;
  grid?: string[];
};
/** Qlib exchange_kwargs 使用比例；表单输入按基点，严格往返避免单位漂移。 */
function portfolio(v: Portfolio) {
  return {
    port_analysis_config: {
      strategy: {
        class: "TopkDropoutStrategy",
        kwargs: { signal: v.version, topk: v.rules.limit, n_drop: v.n_drop },
      },
      backtest: {
        account: v.account,
        exchange_kwargs: {
          deal_price: "open",
          open_cost: v.cost / 10000,
          close_cost: v.close_cost / 10000,
        },
      },
      risk: { max_drawdown_pct: v.stop },
      grid: v.grid ?? [],
    },
    record: [{ class: "PortAnaRecord" }],
  };
}
function decodePortfolio(text: string) {
  const raw = parse(text, { schema: "core", maxAliasCount: 0 }) as ReturnType<
    typeof portfolio
  >;
  const {
    backtest: b,
    strategy: { kwargs: k },
    risk,
    grid,
  } = raw.port_analysis_config;
  const v = {
    version: k.signal,
    rules: { limit: k.topk },
    n_drop: k.n_drop,
    account: b.account,
    cost: Math.round(b.exchange_kwargs.open_cost * 1e8) / 1e4,
    close_cost: Math.round(b.exchange_kwargs.close_cost * 1e8) / 1e4,
    stop: risk.max_drawdown_pct,
    grid,
  };
  if (
    !Array.isArray(grid) ||
    grid.some((s) => !/^([1-35]0|5)\/[125]$/.test(s)) ||
    stringify(portfolio(v), { sortMapEntries: true }) !==
      stringify(raw, { sortMapEntries: true })
  )
    throw Error();
  return v;
}

export function WorkflowYaml({
  backtest = false,
  dataset,
  form,
  keys,
  setFixed,
}: {
  backtest?: boolean;
  dataset?: Dataset["body"];
  form: FormInstance;
  keys: string[];
  setFixed: (v: boolean) => void;
}) {
  function values(): Values {
    const v = form.getFieldsValue(true);
    return dataset
      ? {
          ...dataset,
          rules: { ...dataset.rules, limit: 10 },
          learning: { ...v, ...dataset.learning, series: v.name ?? "模型" },
        }
      : v;
  }
  const [text, edit] = useState<string>();
  const [error, fail] = useState(false);
  return (
    <>
      <Button
        onClick={() => {
          fail(false);
          edit(
            stringify(
              backtest
                ? portfolio(form.getFieldsValue(true))
                : workflow(values()),
            ),
          );
        }}
      >
        编辑 workflow.yaml
      </Button>
      <Drawer
        width={620}
        title="Qlib 工作流 · 观澜本地配置"
        open={text !== undefined}
        onClose={() => edit(undefined)}
        extra={
          <Space>
            <Button
              href={
                "data:text/yaml;charset=utf-8," + encodeURIComponent(text ?? "")
              }
              download="workflow.yaml"
            >
              下载
            </Button>
            <Button
              type="primary"
              onClick={() => {
                try {
                  if (backtest) {
                    form.setFieldsValue(decodePortfolio(text!));
                    edit(undefined);
                    return;
                  }
                  const v = decode(text!, keys);
                  if (dataset) {
                    const current = workflow(values());
                    if (
                      JSON.stringify(workflow(v).task.dataset) !==
                        JSON.stringify(current.task.dataset) ||
                      v.learning.series !== current.experiment_name ||
                      v.rules.limit !== 10
                    )
                      throw Error();
                    const {
                      algorithm,
                      alpha,
                      trees,
                      depth,
                      learning_rate,
                      num_leaves,
                      max_age,
                    } = v.learning;
                    form.setFieldsValue({
                      algorithm,
                      alpha,
                      trees,
                      depth,
                      learning_rate,
                      num_leaves,
                      max_age,
                    });
                    edit(undefined);
                    return;
                  }
                  setFixed(!!v.learning.segments);
                  form.setFieldsValue(v);
                  edit(undefined);
                } catch {
                  fail(true);
                }
              }}
            >
              应用到表单
            </Button>
          </Space>
        }
      >
        <Alert
          type={error ? "error" : "info"}
          message={
            error
              ? "配置无法往返，请检查字段、因子、算法及标签。"
              : backtest
                ? "信号使用模型编号，交易费率使用比例。仅接受本地 TopkDropoutStrategy 配置。"
                : "支持本地处理器、固定分段或滚动前推。模型仅允许修改算法参数，数据集与名称保持只读。应用后检查表单再提交。"
          }
        />
        <Input.TextArea
          aria-label="工作流 YAML"
          value={text}
          maxLength={64000}
          onChange={(e) => edit(e.target.value)}
          style={{ fontFamily: "monospace", height: "70vh", marginTop: 12 }}
        />
      </Drawer>
    </>
  );
}
