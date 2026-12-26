import { ready, useCatalog } from "../collection";
import { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Form,
  Input,
  InputNumber,
  Drawer,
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
  busy: boolean;
  onCancel: () => void;
  onPreview: (payload: {
    schedule_type: ScheduleType;
    schedule_config: ScheduleConfig;
  }) => Promise<SchedulePreviewResult | null>;
  onSave: (code: string, payload: ScheduleUpdatePayload) => void;
}

/**
 * 计划任务频率与基础属性配置抽屉。
 * 支持每日定时、固定间隔与标准 5 位 Cron 三种频率，并实时调用服务端预览未来 3 次预计触发时间。
 */
export function ScheduleConfigDrawer({
  task,
  busy,
  onCancel,
  onPreview,
  onSave,
}: ScheduleConfigDrawerProps) {
  const [showScope, setShowScope] = useState(false);
  const [codes, setCodes] = useState("");
  const [years, setYears] = useState(3);
  const [rate, setRate] = useState(60);
  const symbols = useMemo(
    () => [
      ...new Set(
        codes
          .toUpperCase()
          .split(/[\s,，;；、]+/)
          .filter(Boolean),
      ),
    ],
    [codes],
  );
  const invalid = symbols.find(
    (s) => !/^(?:(SH|SZ|BJ)\.[0-9]{6}|HK\.[0-9]{5})$/.test(s),
  );
  const { data: catalog } = useCatalog(Boolean(task));
  const [source, setSource] = useState("auto");
  const [markets, setMarkets] = useState<string[]>([]);
  const [datasets, setDatasets] = useState<string[]>([]);
  const plan = { source, markets, datasets, symbols, years };
  const verified = ready(plan, catalog);
  const eligible = (ds: string) => catalog?.options[ds]?.[source];
  const choices = catalog?.groups[task?.code ?? ""] ?? [];
  const missing =
    source !== "csv" &&
    datasets.some((ds) => !catalog?.public?.includes(ds)) &&
    markets.some((m) => !symbols.some((s) => s.startsWith(m + ".")));
  const scopeError = invalid
    ? "无效代码 " + invalid.slice(0, 24)
    : symbols.length > 10000
      ? "一次最多配置 10000 个代码"
        : !markets.length || !datasets.length
          ? "请选择市场和数据集"
          : symbols.some((s) => !markets.includes(s.split(".")[0]))
            ? "证券代码不在所选市场内"
            : symbols.length &&
                datasets.some((d) => ["日历", "利率曲线"].includes(d))
              ? "日历、利率曲线按市场采集，请清空代码"
              : missing
                ? "每个市场至少填写一个证券代码"
                : "";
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
    setSource(task.collection?.source ?? "auto");
    setMarkets(task.collection?.markets ?? []);
    setDatasets(task.collection?.datasets ?? []);
    setShowScope(false);
    setCodes(task.collection?.symbols.join(", ") ?? "");
    setYears(task.collection?.years ?? 3);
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
  }, [task]);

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
    if (!task || !name.trim() || previewError) return;
    if (scopeError) return;
    onSave(task.code, {
      collection: plan,
      ...(task.network ? { requests_per_minute: rate } : {}),
      name: name.trim(),
      description: description.trim(),
      enabled,
      schedule_type: scheduleType,
      schedule_config: currentConfig,
    });
  };

  return (
    <Drawer
      open={Boolean(task)}
      width="min(580px, 100vw)"
      destroyOnHidden
      title={task ? `配置计划任务 · ${task.code}` : "配置计划任务"}
      onClose={onCancel}
      footer={<Space style={{display:"flex",justifyContent:"flex-end"}}>
        <Button key="cancel" onClick={onCancel}>
          取消
        </Button>
        <Button
          key="save"
          type="primary"
          loading={busy}
          disabled={
            (enabled && !verified) ||
            !name.trim() ||
            Boolean(previewError || scopeError)
          }
          onClick={handleSubmit}
        >
          保存配置
        </Button>
      </Space>}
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
              placeholder="简述该计划任务的采集范围与边界"
            />
          </Form.Item>

          <>
              <Form.Item label="数据来源" required>
                <Select
                  aria-label="数据来源"
                  value={source}
                  onChange={(v) => {
                    setSource(v);
                    setDatasets([]);
                    setEnabled(false);
                  }}
                  options={Object.entries(catalog?.names ?? {})
                    .filter(([k]) =>
                      choices.some((d) => catalog?.options[d]?.[k]),
                    )
                    .map(([value, label]) => ({ value, label }))}
                />
              </Form.Item>
              <Form.Item label="市场" required>
                <Select
                  mode="multiple"
                  aria-label="采集市场"
                  value={markets}
                  placeholder="选择市场"
                  onChange={(v) => {
                    setMarkets(v);
                    setDatasets(
                      datasets.filter((d) =>
                        v.every((m) => eligible(d)?.includes(m)),
                      ),
                    );
                  }}
                  options={["SH", "SZ", "BJ", "HK"].map((value, i) => ({
                    value,
                    label: ["沪市", "深市", "北交所", "港股"][i],
                    disabled: !choices.some((d) =>
                      eligible(d)?.includes(value),
                    ),
                  }))}
                />
              </Form.Item>
              <Form.Item
                label="数据集"
                required
                extra={
                  source === "csv"
                    ? "读取服务端 inbox 下的 数据集-市场.csv，例如 日历-SH.csv。"
                    : "自动择源仅使用已通过市场验收的接口。"
                }
              >
                <Select
                  aria-label="采集数据集"
                  mode="multiple"
                  value={datasets}
                  placeholder="可合并多项"
                  onChange={setDatasets}
                  options={choices.map((d) => ({
                    label: d,
                    value: d,
                    disabled:
                      !eligible(d) ||
                      !markets.every((m) => eligible(d)?.includes(m)),
                  }))}
                />
              </Form.Item>
              {datasets.length > 0 && markets.length > 0 && !verified && (
                <Alert
                  type="warning"
                  message="所选接口尚未验收，可以保存配置，暂不能启动。"
                />
              )}
          </>
          <Form.Item
            label="抓取范围"
            validateStatus={scopeError ? "error" : undefined}
            help={
              scopeError ||
              "代码留空时仅支持公共数据或所选市场本地文件。"
            }
          >
            <Input.TextArea
              aria-label="证券范围"
              rows={2}
              value={codes}
              placeholder="可批量粘贴 SH.600519、SZ.300750、BJ.920001、HK.00700，使用逗号或换行"
              onChange={(e) => {
                setCodes(e.target.value);
              }}
            />
            <Button
              type="link"
              size="small"
              onClick={() => {
                setCodes("");
              }}
            >
              清空范围
            </Button>
          </Form.Item>
          <Form.Item
            label="历史回溯"
            extra="按业务日期筛选，腾讯日线增量更新并复查近期修订。"
          >
            <Select
              aria-label="历史回溯"
              value={years}
              placeholder="输入代码后设置年数"
              options={Array.from({ length: 10 }, (_, i) => ({
                value: i + 1,
                label: `近 ${i + 1} 年`,
              }))}
              onChange={setYears}
            />
          </Form.Item>
          {task.network && source !== "csv" && (
            <Form.Item
              label="请求上限" extra="同一供应商共享冷却时间。"
            >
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
          <Form.Item>
            <Button disabled={!!scopeError} onClick={() => setShowScope(!showScope)}>
              {showScope ? "收起范围" : "预览采集范围"}
            </Button>
            {showScope && !scopeError && <ScopePreview plan={plan} rate={rate} publicNames={catalog?.public ?? []} />}
          </Form.Item>
          <Form.Item label="自动定时调度">
            <Space>
              <Switch
                aria-label="启用自动调度"
                disabled={!verified && !enabled}
                checked={enabled}
                onChange={setEnabled}
              />
              <Typography.Text type="secondary">
                {enabled
                  ? task.network && source !== "csv"
                    ? "已启用（将按配置频率自动联网同步本任务范围内的标的）"
                    : "已启用本地文件采集"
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

/** 只读草稿，用上海日期及首次全量分页估算，不请求供应商。 */
function ScopePreview({plan, rate, publicNames}: {plan: import("../collection").Selection; rate:number; publicNames:string[]}) {
  const {source, datasets, markets, symbols, years} = plan;
  const end = new Date(Date.now()+8*3600000);
  const daily = datasets.includes("日线") && ["auto","tencent"].includes(source);
  if(daily && datasets.length===1 && end.getUTCHours()<18) end.setUTCDate(end.getUTCDate()-1);
  const start = new Date(end);
  start.setUTCFullYear(end.getUTCFullYear()-years);
  if(start.getUTCMonth()!==end.getUTCMonth()) start.setUTCDate(0);
  const days = Math.round((+end - +start)/86400000)+1;
  const requests = datasets.reduce((n,d)=>n+(publicNames.includes(d) ? markets.length :
    symbols.length * (daily && d==="日线" ? Math.ceil(days/600) : 1)),0);
  return <Alert style={{marginTop:12}} type="info" showIcon
    message={`${markets.join(" / ")} · ${symbols.length ? "已选 "+symbols.length+" 只" : "按市场"} · ${datasets.length} 项`}
    description={<>
      <div>{datasets.join("、")}</div>
      <div>{start.toISOString().slice(0,10)} 至 {end.toISOString().slice(0,10)}</div>
      {source==="csv" ? "本地读取，无网络请求。" :
        `首次粗估 ${requests} 次请求，按限速约 ${Math.ceil(requests*60/rate)} 秒。腾讯日线按 600 天一页，其余按每市场或每只一次估算，实际受分页、增量和重试影响。`}
    </>} />;
}
