import {
  App,
  Alert,
  Button,
  Card,
  Checkbox,
  Drawer,
  Empty,
  Input,
  Popconfirm,
  Select,
  Space,
  Spin,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { request } from "../api";
import { Conditions } from "./Conditions";
import { Results } from "./Results";
import {
  initial,
  markets,
  preset,
  type Catalog,
  type Result,
  type ResultRow,
  type Screen,
  type Strategy,
} from "./model";
import "./screening.css";

/** 保留跨股票页签的编辑状态。任何条件变化都会移除旧结果。 */
export function ScreenerPage({
  active,
  managing,
  openScreen,
  onOpenStock,
}: {
  active: boolean;
  managing: boolean;
  openScreen: () => void;
  onOpenStock: (row: ResultRow) => void;
}) {
  const { message } = App.useApp();
  const { data, error, refetch } = useQuery({
    queryKey: ["collection", "screening"],
    enabled: active,
    queryFn: () => request<Catalog>("screening"),
  });
  const [spec, setSpec] = useState(initial);
  const [result, setResult] = useState<{ spec: Screen; data: Result }>();
  const [busy, setBusy] = useState(false);
  const [drawer, show] = useState<"list" | "save">();
  const [id, edit] = useState<number>();
  const [name, rename] = useState("");
  const current = data?.strategies.find((s) => s.id === id);
  function change(next: Screen) {
    setSpec(next);
    setResult(undefined);
  }
  function apply(next: Screen, strategy?: Strategy) {
    change(next);
    edit(strategy?.id);
    show(undefined);
  }
  async function submit(fn: () => Promise<void>) {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function run(next: Screen) {
    setResult(undefined);
    return submit(async () => {
      const res = await request<Result>("screening/run", "POST", next);
      if (res) setResult({ spec: next, data: res });
    });
  }
  function save(title: string, next: Screen, pinned: boolean, target?: number) {
    return submit(async () => {
      const s = await request<Strategy>(
        "screening/strategies" + (target ? "/" + target : ""),
        target ? "PUT" : "POST",
        { name: title, pinned, spec: next },
      );
      if (s) {
        if (drawer === "save") {
          edit(s.id);
          show(undefined);
        }
        await refetch();
        message.success("策略已保存");
      }
    });
  }
  if (error)
    return (
      <Alert
        type="error"
        message={error.message}
        action={<Button onClick={() => refetch()}>重试</Button>}
      />
    );
  if (!data) return <Spin />;
  const multiple = {
    mode: "multiple" as const,
    allowClear: true,
    showSearch: true,
    optionFilterProp: "label",
    maxTagCount: 2,
    maxCount: 50,
  };
  const strategyList = (
    <>
      {!data.strategies.length && <Empty description="还没有保存的策略" />}
      {data.strategies.map((s) => (
        <div className="sc-block" key={s.id}>
          <div className="sc-flex">
            <strong>{s.name}</strong>
            <Button
              size="small"
              type="text"
              disabled={busy}
              onClick={() => save(s.name, s.spec, !s.pinned, s.id)}
            >
              {s.pinned ? "取消置顶" : "置顶"}
            </Button>
          </div>
          <p>
            {s.spec.universe ? "全市场 A 股" : "我的自选"} ·{" "}
            {s.spec.blocks.length} 组 ·{" "}
            {s.spec.blocks
              .flatMap((b) => b.rules)
              .map((r) => data.metrics.find((m) => m.key === r.field)?.label)
              .join("、")}
          </p>
          <Space wrap>
            <Button
              type="primary"
              disabled={busy}
              onClick={() => {
                openScreen();
                apply(s.spec, s);
                void run(s.spec);
              }}
            >
              运行
            </Button>
            <Button
              onClick={() => {
                openScreen();
                apply(s.spec, s);
              }}
            >
              应用并编辑
            </Button>
            <Button
              onClick={() => {
                apply(s.spec);
                rename(s.name.slice(0, 45) + " 副本");
                show("save");
              }}
            >
              复制
            </Button>
            <Popconfirm
              title="确定删除该策略？"
              onConfirm={() =>
                submit(async () => {
                  await request("screening/strategies/" + s.id, "DELETE");
                  if (id === s.id) edit(undefined);
                  await refetch();
                })
              }
            >
              <Button danger disabled={busy}>
                删除
              </Button>
            </Popconfirm>
          </Space>
        </div>
      ))}
    </>
  );
  return (
    <div className="sc-page">
      {managing ? (
        <>
          <div className="sc-flex">
            <h2>策略管理</h2>
            <Button
              type="primary"
              onClick={() => {
                apply(initial());
                openScreen();
              }}
            >
              新建策略
            </Button>
          </div>
          <Card title={`已保存策略 · ${data.strategies.length}`}>
            {strategyList}
          </Card>
        </>
      ) : (
        <>
          <div className="sc-flex">
            <h2>策略选股</h2>
            <Space wrap>
              <Select
                aria-label="选择策略"
                placeholder="选择已保存策略"
                style={{ width: 180 }}
                value={current?.id}
                options={data.strategies.map((s) => ({
                  label: s.name,
                  value: s.id,
                }))}
                onChange={(value) => {
                  const strategy = data.strategies.find((s) => s.id === value);
                  if (strategy) apply(strategy.spec, strategy);
                }}
              />
              <Button onClick={() => show("list")}>我的策略</Button>
              <Button
                onClick={() => {
                  rename(current?.name ?? "");
                  show("save");
                }}
              >
                保存策略
              </Button>
              <Button onClick={() => apply(initial())}>重置</Button>
              <Button loading={busy} type="primary" onClick={() => run(spec)}>
                执行筛选
              </Button>
            </Space>
          </div>
          <Card>
            <div className="sc-flex">
              <strong>选股范围</strong>
              <Select
                aria-label="选股范围"
                value={spec.universe ? "market" : "watch"}
                options={[
                  { value: "watch", label: "我的自选" },
                  { value: "market", label: "全市场 A 股" },
                ]}
                onChange={(v) =>
                  change({
                    ...spec,
                    universe: v === "market",
                    groups: [],
                    markets: [],
                  })
                }
              />
              <small>
                {current ? "编辑中 · " + current.name : "仅使用本地数据"} ·
                各市场最新日线
              </small>
            </div>
            <div className="sc-scope">
              <Select
                {...multiple}
                disabled={spec.universe}
                aria-label="自选分组"
                placeholder={
                  spec.universe
                    ? "按本地证券名录筛选"
                    : "全部自选分组（含未分组）"
                }
                value={spec.groups}
                options={data.groups.map((g) => ({
                  label: g.name,
                  value: g.id,
                }))}
                onChange={(groups) => change({ ...spec, groups })}
              />
              <Select
                {...multiple}
                aria-label="市场"
                placeholder="全部市场"
                value={spec.markets}
                options={Object.entries(markets)
                  .filter(([m]) => !spec.universe || m !== "HK")
                  .map(([value, label]) => ({
                    value,
                    label,
                  }))}
                onChange={(markets) => change({ ...spec, markets })}
              />
              <Select
                {...multiple}
                aria-label="板块"
                placeholder="全部行业、概念和指数"
                notFoundContent="暂无已采集的板块成员"
                value={spec.boards}
                options={data.boards.map((value) => ({ label: value, value }))}
                onChange={(boards) => change({ ...spec, boards })}
              />
            </div>
            <Space wrap>
              <Checkbox
                checked={!!spec.exclude_st}
                onChange={(e) =>
                  change({ ...spec, exclude_st: e.target.checked })
                }
              >
                排除 ST
              </Checkbox>
              <Checkbox
                checked={!!spec.exclude_suspended}
                onChange={(e) =>
                  change({ ...spec, exclude_suspended: e.target.checked })
                }
              >
                排除停牌
              </Checkbox>
              {(spec.exclude_st || spec.exclude_suspended) && (
                <small>按基准日判断，缺少状态的股票列入数据不足。</small>
              )}
            </Space>
            <Space wrap>
              <small>快捷条件</small>
              {Object.entries(preset).map(([title, rules]) => (
                <Button
                  key={title}
                  onClick={() =>
                    apply({
                      ...spec,
                      logic: "all",
                      blocks: [{ logic: "all", rules }],
                    })
                  }
                >
                  {title}
                </Button>
              ))}
            </Space>
          </Card>
          <Card>
            <Conditions spec={spec} metrics={data.metrics} change={change} />
            <p>
              百分比填 5 表示
              5%。日数按本地已有的市场日线日期计算。排名仅比较同市场范围内数据有效的股票。
            </p>
          </Card>
          {result?.spec === spec ? (
            <Results
              universe={spec.universe}
              data={result.data}
              catalog={data}
              refresh={() => refetch()}
              open={onOpenStock}
            />
          ) : (
            <Card>
              {busy ? (
                <Spin />
              ) : (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description="执行筛选后，可查看命中、未命中和数据不足的股票"
                />
              )}
            </Card>
          )}
        </>
      )}
      <Drawer
        title={drawer === "list" ? "我的策略" : "保存策略"}
        open={active && !!drawer && (!managing || drawer === "save")}
        onClose={() => show(undefined)}
        width={440}
      >
        {drawer === "list" ? (
          strategyList
        ) : (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Input
              aria-label="策略名称"
              placeholder="策略名称"
              maxLength={48}
              value={name}
              onChange={(e) => rename(e.target.value)}
            />
            <Space>
              <Button
                type="primary"
                disabled={!name.trim()}
                loading={busy}
                onClick={() =>
                  save(name, spec, current?.pinned ?? false, current?.id)
                }
              >
                {current ? "更新策略" : "确认保存"}
              </Button>
              {current && (
                <Button
                  disabled={!name.trim() || busy}
                  onClick={() => save(name, spec, false)}
                >
                  另存为
                </Button>
              )}
            </Space>
          </Space>
        )}
      </Drawer>
    </div>
  );
}
