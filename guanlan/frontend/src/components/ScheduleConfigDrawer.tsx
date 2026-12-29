import {Estimate, PlanRules, type Rules} from "./PlanRules";
import { useSources } from "./SourceManager";
import { datasetLabel, onlineDatasetsForGroup, ready, useCatalog } from "../collection";
import { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Drawer,
  Form,
  Input,
  InputNumber,
  Segmented,
  Select,
  Space,
  Switch,
  Tag,
  Typography,
} from "antd";
import { ClockCircleOutlined } from "@ant-design/icons";
import type {
  CronScheduleConfig,
  DailyScheduleConfig,
  IntervalScheduleConfig,
  ScheduleConfig,
  SchedulePreviewResult,
  ScheduleTask,
  ScheduleType,
} from "../types";

const targetLabels: Record<string, string> = {
  industry: "行业名称", concept: "概念名称", index: "中证指数代码",
  pb: "指数名称（市净率）", fund: "基金代码", bond: "可转债代码",
};

const CRON_PRESETS = [
  { label: "工作日 18:05", expr: "5 18 * * 1-5" },
  { label: "每天 00:00", expr: "0 0 * * *" },
  { label: "每 2 小时", expr: "0 */2 * * *" },
  { label: "工作日早晚 09:00/18:00", expr: "0 9,18 * * 1-5" },
];

const DAILY_TIME_PRESETS = ["00:00", "08:30", "18:00", "18:30", "20:00"];

export interface ScheduleUpdatePayload {
  collection?: ScheduleTask["collection"];
  requests_per_minute?: number;
  name: string;
  description: string;
  enabled: boolean;
  schedule_type: ScheduleType;
  schedule_config: ScheduleConfig;
}

interface ScheduleConfigDrawerProps {
  task: ScheduleTask | null;
  watchSymbols: string[];
  busy: boolean;
  onCancel: () => void;
  onGoToWatchlist: () => void;
  onPreview: (payload: {
    schedule_type: ScheduleType;
    schedule_config: ScheduleConfig;
  }) => Promise<SchedulePreviewResult | null>;
  onSave: (code: string, payload: ScheduleUpdatePayload) => void;
}

/**
 * 计划任务频率与采集项配置抽屉。
 * 全市场计划限定交易所，自选计划从「我的自选」推导范围，仅展示可联网采集的数据来源与数据集。
 */
export function ScheduleConfigDrawer({
  task,
  watchSymbols,
  busy,
  onCancel,
  onGoToWatchlist,
  onPreview,
  onSave,
}: ScheduleConfigDrawerProps) {
  const [showScope, setShowScope] = useState(false);
  const quotes = task?.code === "quotes";
  const wide = quotes || task?.code === "universe";
  const requiredDataset = quotes ? "行情快照" : "日线";
  const [exchanges, setExchanges] = useState<string[]>([]);
  const [years, setYears] = useState(3);
  const [retries, setRetries] = useState(1);
  const [delay, setDelay] = useState(2);
  const [rate, setRate] = useState(60);
  const { data: catalog } = useCatalog(Boolean(task));
  const { data: sources } = useSources(Boolean(task));
  const [source, setSource] = useState("auto");
  const [allMembers, setAllMembers] = useState(false);
  const [targets, setTargets] = useState<Record<string, string[]>>({});
  const [datasets, setDatasets] = useState<string[]>([]);

  const allChoices = useMemo(
    () => catalog?.groups[task?.code ?? ""] ?? [],
    [task?.code, catalog],
  );
  const onlineChoices = useMemo(
    () => onlineDatasetsForGroup(task?.code, catalog),
    [task?.code, catalog],
  );
  const eligible = (ds: string) => catalog?.options[ds]?.[source];
  const datasetOptions = useMemo(() => {
    const ordered = [
      ...allChoices.filter((d) => Boolean(eligible(d)?.length)),
      ...allChoices.filter(
        (d) => !eligible(d)?.length && onlineChoices.includes(d),
      ),
      ...allChoices.filter((d) => !onlineChoices.includes(d)),
    ];
    return ordered.map((d) => {
      const mkts = eligible(d) ?? [];
      if (mkts.length > 0) {
        if (source !== "csv" && ["技术指标", "筹码分布"].includes(d)) {
          const input = d === "技术指标" ? "本地日线计算" : "本地日线与换手率估算";
          return { label: d + "（" + input + "）", value: d, disabled: false };
        }
        if (source !== "csv" && ["热门题材榜", "题材龙头"].includes(d)) {
          return { label: d + "（A 股概念板块涨幅排名）", value: d, disabled: false };
        }
        return { label: `${datasetLabel(d)}（${mkts.join("/")}）`, value: d, disabled: false };
      }
      if (!onlineChoices.includes(d)) {
        return { label: `${datasetLabel(d)} · 暂不支持联网`, value: d, disabled: true };
      }
      return {
        label: `${datasetLabel(d)} · 当前来源不支持`,
        value: d,
        disabled: true,
      };
    });
  }, [allChoices, onlineChoices, catalog, source]);

  const [rules,setRules]=useState<Rules>({});
  const custom = !wide && !task?.collection?.symbols?.length && !task?.collection?.markets?.length;
  const activeRules = Object.fromEntries(Object.entries(rules).filter(([ds])=>custom && datasets.includes(ds)));
  const customized=Object.keys(activeRules).length>0;
  const plan = useMemo(
    () => ({ source, datasets, years }),
    [source, datasets, years],
  );
  const isSupported = ready(plan, catalog);

  const publicDatasets = datasets.filter((ds) => catalog?.public.includes(ds));
  const hasStockDataset = datasets.some((ds) => !catalog?.public?.includes(ds));
  const isMember = (d: string) => d === "行业成员" || d === "概念成员";
  const canExpand = task?.code === "boards" && datasets.some(isMember);
  const expanded = canExpand && allMembers;
  const kinds = [...new Set(datasets.filter(ds => !expanded || !isMember(ds)).flatMap((ds) => catalog?.target_kinds?.[ds] ?? []))];
  const effectiveTargets = Object.fromEntries(kinds.map((kind) => [
    kind, targets[kind] ?? catalog?.target_defaults?.[kind] ?? [],
  ]));
  const invalidKind = kinds.find((kind) => {
    const values = effectiveTargets[kind];
    return !values.length || values.length > 20 || values.some((v) =>
      ["index", "fund", "bond"].includes(kind) ? !/^[0-9]{6}$/.test(v) : !v.trim() || v.length > 32);
  });
  const account = sources?.licensed?.[source];
  const accountError = !account ? "" : sources?.options.disabled.includes(source)
    ? "该平台已停用，请在来源管理中启用"
    : !account.can_save || !account.configured ? "请先在来源管理中配置平台凭据" : "";
  const badRule=Object.values(activeRules).some(r=>r.scope==="board"?!r.board?.trim():r.scope==="stocks"&&(!r.stocks?.length||r.stocks.some(s=>!/^((SH|SZ|BJ)\.\d{6}|HK\.\d{5})$/.test(s))));
  const scopeError = (badRule?"请填写板块名称或有效股票代码":"") || accountError || (wide && (!exchanges.length || !datasets.includes(requiredDataset) ||
    exchanges.some(m => !catalog?.options[requiredDataset]?.[source]?.includes(m)) ||
    datasets.some(ds => !exchanges.some(m => catalog?.options[ds]?.[source]?.includes(m))))
    ? "请选择" + requiredDataset + "和来源支持的市场，每个数据集至少匹配一个市场" : invalidKind ? "请填写 1 至 20 个" + targetLabels[invalidKind] + "，代码为六位数字" : catalog && !onlineChoices.length
    ? "本组暂不支持联网采集"
    : !datasets.length ? "请至少选择一个数据集" : "");

  const watchMarkets = useMemo(
    () => [...new Set(watchSymbols.map((s) => s.split(".")[0]).filter(Boolean))],
    [watchSymbols],
  );

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [scheduleType, setScheduleType] = useState<ScheduleType>("daily");
  const [dailyTime, setDailyTime] = useState("18:00");
  const [weekdaysOnly, setWeekdaysOnly] = useState(false);
  const [intervalEvery, setIntervalEvery] = useState<number>(60);
  const [intervalUnit, setIntervalUnit] = useState<"minutes" | "hours">(
    "minutes",
  );
  const [cronExpr, setCronExpr] = useState("0 18 * * 1-5");

  const [preview, setPreview] = useState<SchedulePreviewResult | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);

  useEffect(() => {
    if (!task) return;
    const initialSource =
      task.collection?.source && task.collection.source !== "csv"
        ? task.collection.source
        : "auto";
    setSource(initialSource);
    setRules(task.collection?.rules??{});
    const savedDatasets = (task.collection?.datasets ?? []).filter((d) =>
      !onlineChoices.length || onlineChoices.includes(d),
    );
    setDatasets(wide && !savedDatasets.length ? [requiredDataset] : savedDatasets);
    setExchanges(task.collection?.exchanges ?? ["SH","SZ","BJ"]);
    setAllMembers(task.collection?.all_members ?? false);
    setTargets(task.collection?.targets ?? {});
    setShowScope(false);
    setYears(quotes ? 1 : task.collection?.years ?? (wide ? 5 : 3));
    setRetries(task.collection?.retries ?? 1);
    setDelay(task.collection?.retry_delay ?? 2);
    setRate(task.requests_per_minute ?? 60);
    setName(task.name);
    setDescription(task.description);
    setEnabled(task.enabled);
    setScheduleType(task.schedule_type);

    if (task.schedule_type === "daily") {
      const cfg = task.schedule_config as DailyScheduleConfig;
      setDailyTime(cfg.time || "18:00");
      setWeekdaysOnly(Boolean(cfg.weekdays_only));
    } else if (task.schedule_type === "interval") {
      const cfg = task.schedule_config as IntervalScheduleConfig;
      setIntervalEvery(cfg.every || 60);
      setIntervalUnit(cfg.unit || "minutes");
    } else if (task.schedule_type === "cron") {
      const cfg = task.schedule_config as CronScheduleConfig;
      setCronExpr(cfg.expression || "0 18 * * 1-5");
    }
    setPreview(null);
    setPreviewError(null);
  }, [task, onlineChoices]);

  const currentConfig: ScheduleConfig = useMemo(() => {
    if (scheduleType === "daily") {
      return { time: dailyTime.trim(), weekdays_only: weekdaysOnly };
    }
    if (scheduleType === "interval") {
      return { every: intervalEvery, unit: intervalUnit };
    }
    return { expression: cronExpr.trim() };
  }, [
    scheduleType,
    dailyTime,
    weekdaysOnly,
    intervalEvery,
    intervalUnit,
    cronExpr,
  ]);

  useEffect(() => {
    if (!task) return;
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setPreviewing(true);
      try {
        const res = await onPreview({
          schedule_type: scheduleType,
          schedule_config: currentConfig,
        });
        if (!cancelled) {
          setPreview(res);
          setPreviewError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setPreview(null);
          setPreviewError(
            err instanceof Error ? err.message : "频率配置格式无效",
          );
        }
      } finally {
        if (!cancelled) setPreviewing(false);
      }
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [task, scheduleType, currentConfig, onPreview]);

  const handleSubmit = () => {
    if (!task || !name.trim() || previewError || scopeError) return;
    onSave(task.code, {
      collection: {
        source,
        datasets,
        ...(kinds.length ? { targets: effectiveTargets } : {}),
        retries,
        retry_delay: delay,
        ...(wide ? { exchanges } : {}),
        ...(expanded ? { all_members: true } : {}),
        ...(customized?{rules:activeRules}:{}),
        markets: task.collection?.markets??[],
        symbols: task.collection?.symbols??[],
        years,
      },
      ...(task.network ? { requests_per_minute: rate } : {}),
      name: name.trim(),
      description: description.trim(),
      enabled,
      schedule_type: scheduleType,
      schedule_config: currentConfig,
    });
  };

  // 合并顺序完全相同的市场，候选顺序由后端与执行器共用。
  const routes = datasets.filter(ds=>(activeRules[ds]?.source || source)==="auto").flatMap((ds) => {
    const groups = new Map<string, string[]>();
    for (const [market, providers] of Object.entries(catalog?.auto_routes?.[ds] ?? {})) {
      if (!providers.length) continue;
      const chain = providers[0] === "local" ? "本地计算" :
        providers.map((key) => catalog?.names[key] ?? key).join(" → ") +
          (providers.length === 1 ? "（无备用源）" : "");
      groups.set(chain, [...(groups.get(chain) ?? []), market]);
    }
    return Array.from(groups, ([chain, markets]) => (
      <div key={ds + chain}>{datasetLabel(ds)} · {markets.join("/")} · {chain}</div>
    ));
  });

  const sourceOptions = Object.entries(catalog?.names ?? {})
    .filter(
      ([k]) =>
        k !== "csv" && onlineChoices.some((d) => catalog?.options[d]?.[k]?.length),
    )
    .map(([value, label]) => {
      const platform = sources?.licensed?.[value];
      const status = sources?.options.disabled.includes(value) ? "已停用"
        : platform?.configured && platform.can_save ? "已配置" : "未配置";
      return { value, label: platform ? `${label} · ${status}` : label };
    });

  return (
    <Drawer
      open={Boolean(task)}
      width="min(580px, 100vw)"
      destroyOnHidden
      title={task ? `配置计划任务 · ${task.code}` : "配置计划任务"}
      onClose={onCancel}
      footer={
        <Space style={{ display: "flex", justifyContent: "flex-end" }}>
          <Button key="cancel" onClick={onCancel}>
            取消
          </Button>
          <Button
            key="save"
            type="primary"
            loading={busy}
            disabled={
              (enabled && !isSupported) ||
              !name.trim() ||
              Boolean(previewError || scopeError)
            }
            onClick={handleSubmit}
          >
            保存配置
          </Button>
        </Space>
      }
    >
      {task && (
        <Form layout="vertical">
          <Form.Item label="任务名称" required>
            <Input
              aria-label="任务名称"
              maxLength={64}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如 行情与交易"
            />
          </Form.Item>

          <Form.Item label="任务说明">
            <Input.TextArea
              rows={2}
              maxLength={256}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="简述该计划任务的采集内容与用途"
            />
          </Form.Item>

          <Form.Item label="数据来源" required>
            <Select
              aria-label="数据来源"
              value={sourceOptions.length ? source : undefined}
              placeholder="暂无可用来源"
              disabled={!sourceOptions.length}
              onChange={(v) => {
                setSource(v);
                setDatasets((prev) =>
                  prev.filter((d) => Boolean(catalog?.options[d]?.[v]?.length)),
                );
                setEnabled(false);
              }}
              options={sourceOptions}
            />
          </Form.Item>

          {account && <Alert showIcon type="warning" style={{marginBottom: 16}}
            message="授权平台仅提供沪深 A 股不复权日线"
            description="执行、重试和历史补采可能消耗平台额度。请核对采集范围、回溯年限和账号限速。"/>}
          <Form.Item
            label="采集数据集"
            required
            validateStatus={scopeError ? "error" : undefined}
            help={
              scopeError ||
              (quotes ? "按本地 A 股名录向腾讯批量请求，每批最多 50 只。每股仅保留最新报价。" : wide ? "估值含市值，财务指标含 ROE、净利率等，资金分档为个股资金流。各项仅采集来源支持的市场。" : "公共数据按来源支持的市场采集，个股数据默认匹配我的自选。")
            }
          >
            <Select
              aria-label="采集数据集"
              mode="multiple"
              value={datasets}
              placeholder="可选择一项或多项"
              onChange={setDatasets}
              options={datasetOptions}
            />
          </Form.Item>

          {routes.length > 0 && (
            <Alert type="info" showIcon style={{ marginBottom: 16 }}
              message="自动择源顺序"
              description={<>
                {routes}
                <Typography.Text type="secondary">
                  按市场列出候选来源。执行时跳过已停用或冷却中的来源，实际尝试见历史日志。
                </Typography.Text>
              </>} />
          )}
          {canExpand && (
            <Form.Item label="成员采集范围" extra="开启后，已选的行业成员、概念成员按本地最新板块目录分批采集。先在基础与市场采集板块目录。板块日线和资金仍按指定名称采集。">
              <Space>
                <Switch aria-label="全部目录成员" checked={allMembers} onChange={setAllMembers}/>
                {expanded ? "全部目录成员" : "指定板块成员"}
              </Space>
            </Form.Item>
          )}
          {kinds.map((kind) => (
            <Form.Item key={kind} label={targetLabels[kind]} extra="回车添加，最多 20 项。仅采集已选对象。">
              <Select mode="tags" aria-label={targetLabels[kind]} tokenSeparators={["，", ","]}
                value={effectiveTargets[kind]} maxCount={20}
                onChange={(values: string[]) => setTargets((prev) => ({ ...prev, [kind]: values }))} />
            </Form.Item>
          ))}
          {datasets.some((ds) => catalog?.options[ds]?.akshare || catalog?.options[ds]?.csindex) && (
            <Alert type="info" showIcon message="公开来源按实际返回范围保存。快照不补历史，分时明细不保证逐笔完整。北交所两融、沪市 ETF 份额和行业市盈率仅请求最近工作日。" />
          )}
          {source !== "csv" && datasets.includes("筹码分布") && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message="筹码按最近 120 条本地日线与换手率估算，请在日线更新后执行。"
            />
          )}
          {task.code === "prices" && source !== "csv" && (
            <Alert type="info" showIcon message="勾选技术指标后，本次任务会用自选股本地日线计算指标和评分。同时勾选日线时先更新日线。" />
          )}
          {task.code === "universe" && (
            <Alert type="info" showIcon message="技术指标和评分由后台根据本地日线自动计算，无需单独配置。" />
          )}
          {publicDatasets.length > 0 && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message={kinds.length ? "公共数据按下列对象采集，不受自选股限制" : "全市场采集，不受自选股限制"}
              description={publicDatasets.map((ds) => (
                <div key={ds}>{datasetLabel(ds)} · {expanded && isMember(ds) ? "全部本地目录" : catalog?.target_kinds?.[ds] ? effectiveTargets[catalog.target_kinds[ds]]?.join("、") : ["热门题材榜", "题材龙头"].includes(ds) ? "A 股概念板块" : (eligible(ds) ?? []).join(" / ")}</div>
              ))}
            />
          )}
          {wide && <Form.Item label="全市场范围" required extra={quotes ? "请先采集名录和日历。自动刷新仅在已知开市日 09:30–11:30、13:00–15:05 执行。手动执行可取最近报价。" : "先在基础与市场采集证券名录、交易日历。北交所需导入本地日历。截止日确认开市后才执行日常更新。"}>
            <Select mode="multiple" aria-label="全市场范围" value={exchanges} onChange={setExchanges}
              options={["沪市 A 股","深市 A 股","北交所"].map((label,i)=>({label,value:["SH","SZ","BJ"][i]}))}/>
          </Form.Item>}
          {custom && catalog && datasets.length>0 && <PlanRules catalog={catalog} plan={{...plan,rules:activeRules}} change={setRules}/>}
          {custom && !customized && hasStockDataset && (
            <Alert
              type={watchSymbols.length ? "info" : "warning"}
              showIcon
              style={{ marginBottom: 16 }}
              message={watchSymbols.length
                ? `已自动关联「我的自选」共 ${watchSymbols.length} 只股票（覆盖 ${watchMarkets.join(" / ")}）`
                : "暂无自选股，个股数据将跳过"}
              description={watchSymbols.length
                ? datasets.filter((ds) => !catalog?.public.includes(ds)).map(datasetLabel).join("、")
                : <Button type="link" onClick={() => { onCancel(); onGoToWatchlist(); }}>
                    前往我的自选添加股票
                  </Button>}
            />
          )}

          {datasets.length > 0 && !isSupported && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 16 }}
              message="当前来源暂不支持所选数据集，请重新选择。"
            />
          )}

          {!quotes && <Form.Item
            label="历史回溯"
            extra={
              wide ? "定时任务先更新截止日行情，再按回溯年数补采历史，首次也会补采。手动「更新当日」仅更新截止日。" : task.code === "realtime"
                ? "快照保留当日最新值。五分钟线与「行情与交易」共用数据，同时排队时可复用已成功的采集结果。"
                : "首次按回溯年数请求，实际范围取决于来源。后续按数据类型补缺、回查或刷新，重叠数据集排队执行。"
            }
          >
            <Select
              aria-label="历史回溯"
              value={years}
              options={Array.from({ length: 10 }, (_, i) => ({
                value: i + 1,
                label: `近 ${i + 1} 年`,
              }))}
              onChange={setYears}
            />
          </Form.Item>}

          {task.network && (
            <Space align="start" wrap>
              <Form.Item label="网络异常重试">
                <Select aria-label="网络异常重试" value={retries} onChange={setRetries}
                  options={[0, 1, 2, 3].map((n) => ({ value: n, label: n ? n + " 次" : "不重试" }))} />
              </Form.Item>
              <Form.Item label="重试前等待">
                <Select aria-label="重试前等待" disabled={!retries} value={delay} onChange={setDelay}
                  options={[1, 2, 5, 10, 15, 30].map((n) => ({ value: n, label: n + " 秒" }))} />
              </Form.Item>
            </Space>
          )}
          {task.network && (
            <Form.Item label="请求上限" extra="同一供应商共享冷却时间。">
              <Select
                aria-label="每分钟请求上限"
                value={rate}
                onChange={setRate}
                options={[6, 12, 30, 60, 120, 200].map((n) => ({
                  value: n,
                  label: `每分钟最多 ${n} 次`,
                }))}
              />
            </Form.Item>
          )}

          {!expanded && <Form.Item>
            <Button
              disabled={Boolean(scopeError)}
              onClick={() => setShowScope(!showScope)}
            >
              {showScope ? "收起范围估算" : "预览采集范围"}
            </Button>
            {showScope && !scopeError && <Estimate plan={{...plan,...(wide?{exchanges}:{}),rules:activeRules,symbols:task.collection?.symbols,markets:task.collection?.markets}} rate={rate}/>}
            {showScope && !scopeError && !customized && !wide && (
              <ScopePreview
                source={source}
                datasets={datasets}
                years={years}
                rate={rate}
                watchSymbols={watchSymbols}
                options={catalog?.options ?? {}}
                publicNames={catalog?.public ?? []}
                targets={effectiveTargets}
                targetKinds={catalog?.target_kinds ?? {}}
                eventReports={catalog?.event_reports ?? {}}
              />
            )}
          </Form.Item>}

          <Form.Item label="自动定时调度">
            <Space>
              <Switch
                aria-label="启用自动调度"
                disabled={!isSupported && !enabled}
                checked={enabled}
                onChange={setEnabled}
              />
              <Typography.Text type="secondary">
                {enabled
                  ? "已启用（按配置频率和范围自动采集）"
                  : "已停用（仅支持手动点击「立即执行」）"}
              </Typography.Text>
            </Space>
          </Form.Item>

          <Form.Item label="执行频率模式">
            <Segmented
              block
              value={scheduleType}
              onChange={(val) => setScheduleType(val as ScheduleType)}
              options={[
                { label: "每日定时", value: "daily" },
                { label: "固定间隔", value: "interval" },
                { label: "Cron 表达式", value: "cron" },
              ]}
            />
          </Form.Item>

          {scheduleType === "daily" && (
            <div className="gl-schedule-subpanel">
              <Form.Item label="每日触发时刻（北京时间 HH:mm）">
                <Space wrap>
                  <Input
                    aria-label="触发时刻"
                    style={{ width: 120 }}
                    value={dailyTime}
                    onChange={(e) => setDailyTime(e.target.value)}
                    placeholder="18:00"
                  />
                  {DAILY_TIME_PRESETS.map((preset) => (
                    <Button
                      key={preset}
                      size="small"
                      type={dailyTime === preset ? "primary" : "default"}
                      ghost={dailyTime === preset}
                      onClick={() => setDailyTime(preset)}
                    >
                      {preset}
                    </Button>
                  ))}
                </Space>
              </Form.Item>
              <Form.Item style={{ marginBottom: 0 }}>
                <Space>
                  <Switch
                    aria-label="仅工作日触发"
                    checked={weekdaysOnly}
                    onChange={setWeekdaysOnly}
                  />
                  <span>仅周一至周五触发</span>
                </Space>
              </Form.Item>
            </div>
          )}

          {scheduleType === "interval" && (
            <div className="gl-schedule-subpanel">
              <Form.Item
                label="间隔周期（分钟下限 15 分钟，防止触发数据源限流）"
                style={{ marginBottom: 0 }}
              >
                <Space>
                  <span>每</span>
                  <InputNumber
                    aria-label="间隔数值"
                    min={intervalUnit === "minutes" ? 15 : 1}
                    max={intervalUnit === "minutes" ? 1440 : 168}
                    precision={0}
                    value={intervalEvery}
                    onChange={(v) =>
                      setIntervalEvery(typeof v === "number" ? v : 15)
                    }
                  />
                  <Select
                    aria-label="间隔单位"
                    style={{ width: 100 }}
                    value={intervalUnit}
                    onChange={(u: "minutes" | "hours") => {
                      setIntervalUnit(u);
                      if (u === "minutes" && intervalEvery < 15) {
                        setIntervalEvery(15);
                      }
                      if (u === "hours" && intervalEvery > 168) {
                        setIntervalEvery(24);
                      }
                    }}
                    options={[
                      { label: "分钟", value: "minutes" },
                      { label: "小时", value: "hours" },
                    ]}
                  />
                  <span>执行一次</span>
                </Space>
              </Form.Item>
            </div>
          )}

          {scheduleType === "cron" && (
            <div className="gl-schedule-subpanel">
              <Form.Item
                label="标准 5 位 Cron（分 时 日 月 周，按北京时间计算）"
                style={{ marginBottom: 8 }}
              >
                <Input
                  aria-label="Cron 表达式"
                  value={cronExpr}
                  onChange={(e) => setCronExpr(e.target.value)}
                  placeholder="例如 5 18 * * 1-5"
                  className="gl-tabular"
                />
              </Form.Item>
              <Space size={[6, 6]} wrap>
                {CRON_PRESETS.map((item) => (
                  <Tag
                    key={item.expr}
                    color={
                      cronExpr.trim() === item.expr ? "processing" : undefined
                    }
                    style={{ cursor: "pointer" }}
                    onClick={() => setCronExpr(item.expr)}
                  >
                    {item.label}（{item.expr}）
                  </Tag>
                ))}
              </Space>
            </div>
          )}

          <div className="gl-schedule-preview">
            {previewError ? (
              <Alert type="error" showIcon message={previewError} />
            ) : (
              <div className="gl-preview-box">
                <div className="gl-preview-header">
                  <Space size={6}>
                    <ClockCircleOutlined />
                    <Typography.Text strong>
                      {previewing
                        ? "正在计算触发预览…"
                        : `频率预览：${preview?.schedule_summary ?? "—"}`}
                    </Typography.Text>
                  </Space>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    时区：{task.timezone}
                  </Typography.Text>
                </div>
                {preview?.next_runs?.length ? (
                  <ul className="gl-preview-list gl-tabular">
                    {preview.next_runs.map((iso, idx) => (
                      <li key={iso}>
                        第 {idx + 1} 次：{new Date(iso).toLocaleString()}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            )}
          </div>
        </Form>
      )}
    </Drawer>
  );
}

/** 只读草稿，基于当前「我的自选」股票和上海日期估算首次全量请求，不请求供应商。 */
function ScopePreview({
  source,
  datasets,
  years,
  rate,
  watchSymbols,
  options,
  publicNames,
  targets, targetKinds,
  eventReports,
}: {
  source: string;
  datasets: string[];
  years: number;
  rate: number;
  watchSymbols: string[];
  options: Record<string, Record<string, string[]>>;
  publicNames: string[];
  targets: Record<string, string[]>;
  targetKinds: Record<string, string>;
  eventReports: Record<string, number>;
}) {
  const end = new Date(Date.now() + 8 * 3600000);
  const daily = datasets.includes("日线") && ["auto", "tencent"].includes(source);
  if (daily && datasets.length === 1 && end.getUTCHours() < 16) {
    end.setUTCDate(end.getUTCDate() - 1);
  }
  const start = new Date(end);
  start.setUTCFullYear(end.getUTCFullYear() - years);
  if (start.getUTCMonth() !== end.getUTCMonth()) start.setUTCDate(0);
  const days = Math.round((+end - +start) / 86400000) + 1;

  const coveredMarkets = new Set<string>();
  const matchedStocks = new Set<string>();
  const hasStocks = datasets.some((ds) => !publicNames.includes(ds));
  const requests = datasets.reduce((total, ds) => {
    const supported = options[ds]?.[source] ?? [];
    const segments = (eventReports[ds] ?? 0) * Math.ceil(days / 31);
    if (publicNames.includes(ds)) {
      supported.forEach((m) => coveredMarkets.add(m));
      const kind = targetKinds[ds];
      const count = targets[kind]?.length;
      if (count) return total + count * (kind === "fund" ? years + 1 : 1);
      if (["商誉减值专题", "商誉减值预期专题"].includes(ds)) return total + years * 4;
      return total + (segments || supported.length);
    }
    const matched = watchSymbols.filter((s) =>
      supported.includes(s.split(".")[0]),
    );
    matched.forEach((s) => {
      matchedStocks.add(s);
      coveredMarkets.add(s.split(".")[0]);
    });
    if (source !== "csv" && ["技术指标", "筹码分布"].includes(ds)) return total;
    return (
      total +
      matched.length * (segments || (daily && ds === "日线" ? Math.ceil(days / 600) : 1))
    );
  }, 0);

  return (
    <Alert
      style={{ marginTop: 12 }}
      type="info"
      showIcon
      message={`自动匹配 ${[...coveredMarkets].join(" / ") || "无匹配市场"} · ${hasStocks ? `自选 ${matchedStocks.size} 只` : Object.keys(targets).length ? "按指定对象" : "全市场"} · ${datasets.length} 项数据集`}
      description={
        <>
          <div>{datasets.map(datasetLabel).join("、")}</div>
          <div>
            {start.toISOString().slice(0, 10)} 至 {end.toISOString().slice(0, 10)}
          </div>
          <div>
            首次粗估 {requests} 次请求，按限速约 {Math.ceil((requests * 60) / rate)}{" "}
            秒。事件报表按每 31 天一段估算，个股事件逐股计算，腾讯日线按 600 天一页估算，实际次数受分页、增量和重试影响。
          </div>
        </>
      }
    />
  );
}
