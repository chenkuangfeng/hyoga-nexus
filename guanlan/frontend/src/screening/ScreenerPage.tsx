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
import { hashKey, useQuery } from "@tanstack/react-query";
import { FilterOutlined, MenuFoldOutlined } from "@ant-design/icons";
import { useLayoutEffect, useRef, useState } from "react";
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

/** 统一服务端默认值及字段顺序，撤销编辑后自动消除过期提示。 */
function criteriaKey(spec: Screen) {
  return hashKey([
    {
      exclude_st: false,
      exclude_suspended: false,
      ...spec,
      blocks: spec.blocks.map((b) => ({
        ...b,
        rules: b.rules.map((r) => ({ ...r, other: r.other ?? null })),
      })),
    },
  ]);
}

/** 保留跨股票页签的编辑状态。保留成功请求的条件快照，避免把旧结果当作新筛选。 */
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
  const [spec, change] = useState(initial);
  const [result, setResult] = useState<{
    spec: Screen;
    data: Result;
    revision: number;
  }>();
  const area = useRef<HTMLDivElement>(null);
  const [compact, setCompact] = useState(false);
  const [folded, setFolded] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [width, setWidth] = useState(320);
  const [running, setRunning] = useState(false);
  const changed = result && criteriaKey(result.spec) !== criteriaKey(spec);
  // 工作台可切换顶栏、页签和侧导航，按实际剩余空间布局。
  useLayoutEffect(() => {
    const node = area.current;
    if (!active || managing || !node) return;
    function measure() {
      if (!node) return;
      const rect = node.getBoundingClientRect();
      node.style.height = Math.max(420, window.innerHeight - rect.top) + "px";
      setCompact(rect.width < 840);
      if (rect.width >= 840) setMobileOpen(false);
    }
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    const bar = document.querySelector(".gl-workspace-topbar");
    if (bar) observer.observe(bar);
    window.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [active, managing, !!data, !!error]);
  function reveal() {
    setFolded(false);
    setMobileOpen(managing || compact);
  }
  function resize(value: number) {
    setWidth(Math.min(440, Math.max(290, value)));
  }
  const [busy, setBusy] = useState(false);
  const [drawer, show] = useState<"list" | "save">();
  const [id, edit] = useState<number>();
  const [name, rename] = useState("");
  const current = data?.strategies.find((s) => s.id === id);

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
    setMobileOpen(false);
    setRunning(true);
    return submit(async () => {
      const res = await request<Result>("screening/run", "POST", next);
      if (res)
        setResult((prev) => ({
          spec: next,
          data: res,
          revision: (prev?.revision ?? 0) + 1,
        }));
    }).finally(() => setRunning(false));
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
  const filters = (
    <div className="sc-filters">
      <div className="sc-controls">
        <details open>
          <summary>选股范围 · 全市场 A 股</summary>
          <div className="sc-scope">
            <Select
              {...multiple}
              aria-label="市场"
              placeholder="全部市场"
              value={spec.markets}
              options={Object.entries(markets).map(([value, label]) => ({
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
        </details>
        <details open>
          <summary>快捷条件</summary>
          <div className="sc-presets">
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
          </div>
        </details>
        <Conditions spec={spec} metrics={data.metrics} change={change} />
        <small>
          百分比填 5 表示
          5%。日数按本地市场日线日期计算，排名仅比较同市场内有效数据。
        </small>
      </div>
      <footer>
        <Button onClick={() => apply(initial())}>重置</Button>
        <Button loading={busy} type="primary" onClick={() => run(spec)}>
          执行筛选
        </Button>
      </footer>
    </div>
  );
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
            全市场 A 股 · {s.spec.blocks.length} 组 ·{" "}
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
                reveal();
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
    <div ref={area} className={managing ? "sc-page" : "sc-page sc-workbench"}>
      {managing ? (
        <>
          <div className="sc-flex">
            <h2>策略管理</h2>
            <Button
              type="primary"
              onClick={() => {
                apply(initial());
                reveal();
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
            <Space>
              <h2>策略选股</h2>
              <Button
                icon={
                  compact || folded ? <FilterOutlined /> : <MenuFoldOutlined />
                }
                aria-label={compact || folded ? "筛选条件" : "收起条件"}
                aria-expanded={compact ? mobileOpen : !folded}
                onClick={() =>
                  compact ? setMobileOpen(true) : setFolded(!folded)
                }
              >
                {compact || folded ? "筛选条件" : "收起条件"}
              </Button>
            </Space>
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
                  if (strategy) {
                    apply(strategy.spec, strategy);
                    reveal();
                  }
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
            </Space>
          </div>
          <div className="sc-split">
            {compact ? (
              <Drawer
                title="筛选条件"
                placement="left"
                width="min(360px, 100vw)"
                styles={{ body: { padding: 0 } }}
                open={active && mobileOpen}
                onClose={() => setMobileOpen(false)}
              >
                {filters}
              </Drawer>
            ) : (
              <>
                <aside hidden={folded} style={{ width }}>
                  {filters}
                </aside>
                {!folded && (
                  <div
                    role="separator"
                    aria-orientation="vertical"
                    aria-label="调整条件栏宽度"
                    aria-valuemin={290}
                    aria-valuemax={440}
                    aria-valuenow={width}
                    tabIndex={0}
                    className="sc-grip"
                    onPointerDown={(e) =>
                      e.currentTarget.setPointerCapture(e.pointerId)
                    }
                    onPointerMove={(e) => {
                      if (e.currentTarget.hasPointerCapture(e.pointerId))
                        resize(
                          e.clientX -
                            e.currentTarget.parentElement!.getBoundingClientRect()
                              .left -
                            6,
                        );
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
                        e.preventDefault();
                        resize(width + (e.key === "ArrowLeft" ? -10 : 10));
                      }
                    }}
                  />
                )}
              </>
            )}
            <section
              className="sc-output"
              aria-label="筛选结果"
              aria-busy={running}
            >
              <div className="sc-flex sc-summary">
                <strong>
                  {result
                    ? "筛选结果 · " + result.data.rows.length + " 只"
                    : "筛选结果"}
                </strong>
                <small>
                  {current
                    ? "编辑中 · " + current.name
                    : "仅使用本地数据 · 各市场最新日线"}
                </small>
                {running ? (
                  <Spin size="small" />
                ) : changed ? (
                  <span role="status">条件已修改，待重新筛选</span>
                ) : null}
              </div>
              {result ? (
                <Results
                  key={result.revision}
                  data={result.data}
                  catalog={data}
                  refresh={() => refetch()}
                  open={onOpenStock}
                />
              ) : (
                <div className="sc-blank">
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description={
                      running
                        ? "正在筛选股票…"
                        : "执行筛选后，可查看命中、未命中和数据不足的股票"
                    }
                  >
                    {(compact || folded) && (
                      <Button
                        type="primary"
                        disabled={busy}
                        onClick={() => run(spec)}
                      >
                        执行筛选
                      </Button>
                    )}
                  </Empty>
                </div>
              )}
            </section>
          </div>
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
