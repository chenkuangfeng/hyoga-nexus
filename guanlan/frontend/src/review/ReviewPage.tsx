import {drill} from "../features/overview/context";
import { useEffect, useState } from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Collapse,
  Flex,
  Input,
  InputNumber,
  Select,
  Space,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import { request } from "../api";
import { Emotion, Overview, Radar, Seats } from "./Panels";
import { Records, Study } from "./Research";
import {
  download,
  exchanges,
  Grid,
  Hint,
  modes,
  options,
  show,
  type Index,
  type Outcome,
  type Rule,
  type Scope,
  type Snapshot,
} from "./shared";

/** 生成与读取快照由同一操作锁串行化，历史页不复用揭晓结果。 */
export function ReviewPage({ active }: { active: boolean }) {
  const { message } = App.useApp();
  const today = new Date().toLocaleDateString("sv-SE", {
    timeZone: "Asia/Shanghai",
  });
  const [spec, setSpec] = useState<Scope>({
    market: drill("/reviews")?.market??"SH",
    day: drill("/reviews")?.day??today,
    mode: "lightweight",
    symbols: [],
    window: 20,
  });
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [tab, setTab] = useState("总览");
  const [busy, setBusy] = useState(false);
  const [baseline, setBaseline] = useState<Snapshot | null>(null);
  const index = useQuery({
    queryKey: ["reviews"],
    queryFn: () => request<Index>("reviews"),
    enabled: active,
  });
  const data = index.data;
  const [playing, setPlaying] = useState(false);
  const current = snapshot?.payload.spec;
  const dates = new Map<string, number>();
  for (const v of data?.versions ?? []) {
    if (
      current &&
      v.market === current.market &&
      v.scope === current.mode &&
      JSON.stringify(v.symbols) === JSON.stringify(current.symbols) &&
      !dates.has(v.day)
    )
      dates.set(v.day, v.id);
  }
  const ordered = [...dates.keys()].sort();
  const pos = ordered.indexOf(current?.day ?? "");
  const next = dates.get(ordered[pos + 1]),
    prior = dates.get(ordered[pos - 1]);
  useEffect(() => {
    if (!playing || busy || !active) return;
    if (!next) {
      setPlaying(false);
      return;
    }
    const timer = setTimeout(() => open(next), 4000);
    return () => clearTimeout(timer);
  }, [playing, busy, active, next]);

  async function run(task: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    try {
      await task();
      await index.refetch();
    } catch (e) {
      setPlaying(false);
      message.error(e instanceof Error ? e.message : "复盘操作失败");
    } finally {
      setBusy(false);
    }
  }
  function open(id?: number, compare = false) {
    return run(async () => {
      const result = id
        ? await request<Snapshot>("reviews/" + id)
        : await request<Snapshot>("reviews/generate", "POST", spec);
      if (!result) return;
      if (compare) {
        setBaseline(result);
        return;
      }
      setSnapshot(result);
      setOutcome(null);
      setBaseline(null);
      setSpec(result.payload.spec);
      setTab("总览");
    });
  }
  function save(rule: Rule) {
    const {
      kind,
      label,
      threshold,
      active,
      text,
      group,
      status,
      scheduled,
      symbol,
      url,
    } = rule;
    return run(async () => {
      await request("reviews/records", "POST", {
        kind,
        label,
        threshold,
        active,
        text,
        group,
        status,
        scheduled,
        symbol,
        url,
      });
      message.success("已保存");
    });
  }
  if (!data && index.isError)
    return (
      <Alert
        type="error"
        showIcon
        message="复盘目录读取失败"
        description={
          index.error instanceof TypeError
            ? "无法连接复盘接口，请检查网络和观澜 API 服务。"
            : index.error.message
        }
        action={
          <Button loading={index.isFetching} onClick={() => void index.refetch()}>
            重新加载
          </Button>
        }
      />
    );
  if (!data) return <Card loading>正在载入</Card>;
  const id = snapshot?.id,
    r = snapshot?.payload;
  const patch = (next: Partial<Scope>) => setSpec({ ...spec, ...next });
  const configs = {
    weights: "情绪",
    stock_weights: "个股",
    theme_weights: "题材",
  };
  const versions = data.versions.filter(
    (v) => v.market === spec.market && v.scope === spec.mode,
  );
  const views: Record<string, React.ReactNode> = {};
  if (r && id) {
    views["总览"] = <Overview r={r} jump={setTab} />;
    views["情绪"] = <Emotion r={r} />;
    views["热点"] = <Radar r={r} />;
    views["席位"] = <Seats r={r} save={save} />;
    views["联合研究"] = (
      <Study
        r={r}
        id={id}
        index={data}
        save={save}
        outcome={outcome}
        judge={(body) =>
          run(async () => {
            await request("reviews/" + id + "/cases", "POST", body);
            setOutcome(null);
            message.success("判断已冻结");
          })
        }
        reveal={(caseId) =>
          run(async () =>
            setOutcome(
              await request<Outcome>(
                "reviews/cases/" + caseId + "/reveal",
                "POST",
              ),
            ),
          )
        }
      />
    );
    views["覆盖"] = (
      <Grid
        rows={Object.entries(r.coverage).map(([name, row]) => ({
          name,
          ...row,
        }))}
        fields={{
          name: "数据集",
          count: "窗口记录",
          providers: "来源",
          from: "起始",
          to: "截止",
        }}
      />
    );
  }
  views["关注"] = (
    <Flex vertical gap="middle">
      <Records kind="watch" index={data} save={save} />
      <Records kind="tag" index={data} save={save} />
      <Card title="站内提醒">
        <Grid
          rows={data.alerts}
          fields={{ created_at: "时间", message: "提醒" }}
          action={(row) => (
            <Button onClick={() => open(row.snapshot_id)}>原复盘</Button>
          )}
        />
      </Card>
    </Flex>
  );
  views["日历"] = <Records kind="event" index={data} save={save} r={r} />;
  views["笔记"] = <Records kind="note" index={data} save={save} />;
  views["历史回放"] = (
    <Flex vertical gap="middle">
      <Card title="冻结版本">
        <Grid
          rows={data.versions}
          fields={{
            id: "版本",
            market: "市场",
            day: "交易日",
            scope: "范围",
            created_at: "生成时间",
          }}
          action={(row) => (
            <Space>
              <Button onClick={() => open(row.id)}>回放</Button>
              {id &&
                r &&
                row.id !== id &&
                row.day === r.spec.day &&
                row.scope === r.spec.mode &&
                JSON.stringify(row.symbols) ===
                  JSON.stringify(r.spec.symbols) &&
                row.market === r.spec.market && (
                  <Button onClick={() => open(row.id, true)}>对比</Button>
                )}
            </Space>
          )}
        />
        {r && id && baseline && (
          <Grid
            rows={[snapshot!, baseline].map((s) => ({
              id: s.id,
              stage: s.payload.stage,
              stock: s.payload.stocks.length,
              seats: s.payload.seats.length,
              themes: s.payload.themes.length,
              gaps: s.payload.gaps,
            }))}
            fields={{
              id: "版本",
              stage: "阶段",
              stock: "个股",
              seats: "席位明细",
              themes: "题材",
              gaps: "缺口",
            }}
          />
        )}
      </Card>
      <Card title="已存判断">
        <Grid
          rows={data.cases}
          fields={{ snapshot_id: "版本", judgment: "判断", symbols: "证券" }}
          action={(row) => (
            <Button onClick={() => open(row.snapshot_id)}>回到当日</Button>
          )}
        />
      </Card>
    </Flex>
  );
  return (
    <Flex vertical gap="middle">
      <Flex align="center" justify="space-between" wrap gap="small">
        <Typography.Title level={4} style={{ margin: 0 }}>
          盘后复盘
        </Typography.Title>
        <Hint type="secondary">仅查询本地数据 · 生成后保存版本</Hint>
      </Flex>
      <Card size="small">
        <Flex wrap gap="small">
          <Select
            aria-label="复盘市场"
            style={{ width: 110 }}
            options={options(exchanges)}
            value={spec.market}
            onChange={(market) => patch({ market, symbols: [] })}
          />
          <Input
            type="date"
            aria-label="复盘日期"
            max={today}
            style={{ width: 165 }}
            value={spec.day}
            onChange={(e) => patch({ day: e.target.value })}
          />
          <Select
            aria-label="统计范围"
            style={{ width: 135 }}
            options={options(modes)}
            value={spec.mode}
            onChange={(mode) => patch({ mode, symbols: [] })}
          />
          {spec.mode === "pool" && (
            <Select
              mode="tags"
              aria-label="指定证券"
              placeholder="自选或输入交易所.代码"
              style={{ minWidth: 235, maxWidth: "100%" }}
              maxTagCount={3}
              options={data.symbols
                .filter((s) => s.startsWith(spec.market + "."))
                .map((value) => ({ value }))}
              value={spec.symbols}
              onChange={(symbols) => patch({ symbols })}
            />
          )}
          <Select
            aria-label="席位窗口"
            style={{ width: 150 }}
            options={[5, 20, 60, 90, 120, 250].map((value) => ({
              value,
              label: "席位 · " + value + " 日",
            }))}
            value={spec.window}
            onChange={(window) => patch({ window })}
          />
          <Button
            type="primary"
            loading={busy}
            onClick={() => open()}
            disabled={
              !spec.day ||
              spec.day > today ||
              (spec.mode === "pool" && !spec.symbols.length)
            }
          >
            生成复盘
          </Button>
          {id && (
            <Button onClick={() => download("复盘-" + id, snapshot)}>
              导出当前版
            </Button>
          )}
        </Flex>
        <Collapse
          ghost
          items={[
            {
              key: "config",
              label: "评分权重与历史版本",
              children: (
                <Flex wrap gap="small">
                  {(Object.keys(configs) as (keyof typeof configs)[]).map(
                    (key) => (
                      <Flex
                        key={key}
                        justify="start"
                        wrap
                        gap="small"
                        align="center"
                      >
                        <strong>{configs[key]}</strong>
                        {Object.entries(spec[key] || data[key]).map(
                          ([k, v]) => (
                            <InputNumber
                              key={k}
                              aria-label={configs[key] + k}
                              min={1}
                              max={100}
                              precision={0}
                              addonBefore={k}
                              style={{ width: 165 }}
                              value={v}
                              onChange={(n) =>
                                patch({
                                  [key]: {
                                    ...(spec[key] || data[key]),
                                    [k]: n || 1,
                                  },
                                })
                              }
                            />
                          ),
                        )}
                      </Flex>
                    ),
                  )}
                  <Button
                    onClick={() =>
                      patch({
                        weights: data.weights,
                        stock_weights: data.stock_weights,
                        theme_weights: data.theme_weights,
                      })
                    }
                  >
                    默认权重
                  </Button>
                  <Hint>
                    修改后点击生成复盘保存新版本。载入历史版本可恢复当时的权重。
                  </Hint>
                  <Select
                    placeholder="载入历史版本"
                    style={{ width: 200 }}
                    value={null}
                    onChange={(v) => open(Number(v))}
                    options={versions.map((x) => ({
                      value: x.id,
                      label: x.day + " · #" + x.id,
                    }))}
                  />
                </Flex>
              ),
            },
          ]}
        />
      </Card>
      {r && (
        <>
          <Flex align="center" wrap gap="small">
            <Tag color="blue">
              {id ? "#" + id : "未发布"} · {exchanges[r.spec.market]} ·{" "}
              {modes[r.spec.mode]} · {r.version}
            </Tag>
            <strong>
              {r.first} 至 {r.spec.day}
            </strong>
            <Hint>
              有效 / 预期　{show(r.budget.valid)} / {show(r.budget.expected)}
              　停牌 {show(r.budget.suspended)}　估算缺口{" "}
              {r.budget.estimated_rows} 行
            </Hint>
          </Flex>
          {!!r.gaps.length && (
            <Alert
              type={r.blocked ? "warning" : "info"}
              message={r.gaps.join(" · ")}
              description={
                r.budget.missing.length
                  ? "缺少 " +
                    r.budget.missing.slice(0, 8).join("、") +
                    (r.budget.missing.length > 8 ? " 等" : "")
                  : undefined
              }
            />
          )}
        </>
      )}
      {id && (
        <Flex wrap gap="small" align="center">
          <Hint>相同范围的冻结版本</Hint>
          <Button disabled={!prior || busy} onClick={() => open(prior)}>
            上一个交易日
          </Button>
          <Button disabled={!next || busy} onClick={() => open(next)}>
            下一个交易日
          </Button>
          <Button
            disabled={!next && !playing}
            onClick={() => setPlaying(!playing)}
          >
            {playing ? "暂停" : "连续回放"}
          </Button>
        </Flex>
      )}
      {r && JSON.stringify(spec) !== JSON.stringify(r.spec) && (
        <Alert type="info" message="筛选设置已变更，下方仍为上次生成的版本。" />
      )}
      <Tabs
        key={id ?? "index"}
        activeKey={views[tab] ? tab : Object.keys(views)[0]}
        onChange={setTab}
        items={Object.entries(views).map(([key, children]) => ({
          key,
          label: key,
          children,
        }))}
      />
    </Flex>
  );
}
