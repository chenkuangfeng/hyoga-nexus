import { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Form,
  Input,
  InputNumber,
  Modal,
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
  scope?: ScheduleTask["scope"];
  requests_per_minute?: number;
  name: string;
  description: string;
  enabled: boolean;
  schedule_type: ScheduleType;
  schedule_config: ScheduleConfig;
}

interface ScheduleConfigModalProps {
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
 * 计划任务频率与基础属性配置弹窗。
 * 支持每日定时、固定间隔与标准 5 位 Cron 三种频率，并实时调用服务端预览未来 3 次预计触发时间。
 */
export function ScheduleConfigModal({
  task,
  busy,
  onCancel,
  onPreview,
  onSave,
}: ScheduleConfigModalProps) {
  const [custom, setCustom] = useState(false);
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
  const scopeError = invalid
    ? "无效代码 " + invalid.slice(0, 24)
    : symbols.length > 10000
      ? "一次最多配置 10000 个代码"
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
    setCustom(Boolean(task.scope));
    setCodes(task.scope?.symbols.join(", ") ?? "");
    setYears(task.scope?.years ?? 3);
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
      ...(custom ? { scope: { symbols, years } } : {}),
      ...(task.network ? { requests_per_minute: rate } : {}),
      name: name.trim(),
      description: description.trim(),
      enabled,
      schedule_type: scheduleType,
      schedule_config: currentConfig,
    });
  };

  return (
    <Modal
      open={Boolean(task)}
      width={560}
      destroyOnHidden
      title={task ? `配置计划任务 · ${task.code}` : "配置计划任务"}
      onCancel={onCancel}
      footer={[
        <Button key="cancel" onClick={onCancel}>
          取消
        </Button>,
        <Button
          key="save"
          type="primary"
          loading={busy}
          disabled={!name.trim() || Boolean(previewError || scopeError)}
          onClick={handleSubmit}
        >
          保存配置
        </Button>,
      ]}
    >
      {task && (
        <Form layout="vertical">
          <Form.Item label="任务名称" required>
            <Input
              aria-label="任务名称"
              maxLength={64}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如 日线同步"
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

          <Form.Item
            label={task.network ? "抓取范围" : "预览范围"}
            validateStatus={scopeError ? "error" : undefined}
            help={
              scopeError ||
              (custom
                ? symbols.length
                  ? `已选 ${symbols.length} 只，自动去重。仅影响本任务。`
                  : "空范围不会派发任务。"
                : "未单独设置，沿用已有授权（如有）。输入代码后仅使用本任务范围。")
            }
          >
            <Input.TextArea
              aria-label="证券范围"
              rows={2}
              value={codes}
              placeholder="可批量粘贴 SH.600519、SZ.300750、BJ.920001、HK.00700，使用逗号或换行"
              onChange={(e) => {
                setCustom(true);
                setCodes(e.target.value);
              }}
            />
            <Button
              type="link"
              size="small"
              onClick={() => {
                setCustom(true);
                setCodes("");
              }}
            >
              清空范围
            </Button>
          </Form.Item>
          <Form.Item
            label="历史回溯"
            extra="从最近可采日期向前回溯，已有数据按增量更新。"
          >
            <Select
              aria-label="历史回溯"
              value={custom ? years : undefined}
              placeholder="输入代码后设置年数"
              disabled={!custom}
              options={Array.from({ length: 10 }, (_, i) => ({
                value: i + 1,
                label: `近 ${i + 1} 年`,
              }))}
              onChange={setYears}
            />
          </Form.Item>
          {task.network && (
            <Form.Item
              label="日线来源与请求上限"
              extra="腾讯主入口优先，沪深港可用腾讯备用入口。共享限额，限流后至少冷却 5 分钟。独立供应商待验证。"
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
          <Form.Item label="自动定时调度">
            <Space>
              <Switch
                aria-label="启用自动调度"
                checked={enabled}
                onChange={setEnabled}
              />
              <Typography.Text type="secondary">
                {enabled
                  ? task.network
                    ? "已启用（将按配置频率自动联网同步本任务范围内的标的）"
                    : "已启用（将按配置频率自动离线生成计划预览）"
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
    </Modal>
  );
}
