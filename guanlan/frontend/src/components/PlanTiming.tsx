import { useState } from "react";
import {
  Button,
  Checkbox,
  Flex,
  Input,
  InputNumber,
  Radio,
  Select,
  Typography,
} from "antd";
import type { Clock } from "./ScheduleConfigDrawer";

const weekdays = Array.from("一二三四五六日", (d, i) => ({
  label: "周" + d,
  value: (i + 1) % 7,
}));
const presets: Record<string, string> = {
  quality: "02:00",
  base: "07:00",
  close: "16:00",
  capital: "17:00",
  finance: "20:00",
  other: "21:00",
};
const steps = [1, 3, 5, 10, 15, 30];
const market = (step: number) => "*/" + step + " 9-11,13-15 * * 1-5";
const pad = (n: string) => n.padStart(2, "0");

/** 只识别可无损还原的星期和盘中规则，其他表达式保留在高级模式。 */
function decode(plan: Pick<Clock, "code" | "schedule_type" | "config">) {
  const c = plan.config,
    expr = c.expression ?? "";
  const week = expr.match(
    /^([0-5]?\d) ([01]?\d|2[0-3]) \* \* ([0-6](?:,[0-6])*)$/,
  );
  const step = steps.find((n) => market(n) === expr);
  const mode =
    plan.schedule_type === "daily"
      ? c.weekdays_only
        ? "work"
        : "daily"
      : plan.schedule_type === "interval"
        ? "interval"
        : week
          ? "week"
          : plan.code === "live" && step
            ? "market"
            : "cron";
  return {
    mode,
    step: step ?? 5,
    at: week
      ? pad(week[2]) + ":" + pad(week[1])
      : (c.time ?? presets[plan.code] ?? "10:00"),
    days: week ? week[3].split(",").map(Number) : [1],
  };
}

export function frequencyLabel(plan: Clock) {
  const { mode, step, days, at } = decode(plan);
  if (mode === "market") return "盘中每 " + step + " 分钟";
  if (mode === "week")
    return (
      weekdays
        .filter((d) => days.includes(d.value))
        .map((d) => d.label)
        .join("、") +
      " " +
      at
    );
  return plan.summary;
}

/** 切换频率保留各模式草稿，只向父表单提交当前模式对应的调度协议。 */
export function PlanTiming({
  plan,
  onChange,
}: {
  plan: Pick<Clock, "code" | "schedule_type" | "config">;
  onChange: (kind: string, c: Clock["config"]) => void;
}) {
  const [draft, set] = useState(() => ({
    ...decode(plan),
    every: plan.config.every ?? 30,
    unit: plan.config.unit ?? "minutes",
    expression: plan.config.expression ?? "0 17 * * 1-5",
  }));
  const { mode, step, days, at, every, unit, expression } = draft;
  const live = plan.code === "live",
    trading = ["capital", "close"].includes(plan.code);
  function edit(patch: Partial<typeof draft>) {
    const d = { ...draft, ...patch };
    set(d);
    if (d.mode === "interval")
      return onChange("interval", { every: d.every, unit: d.unit });
    if (d.mode === "market")
      return onChange("cron", { expression: market(d.step) });
    if (d.mode === "cron")
      return onChange("cron", { expression: d.expression });
    if (d.mode === "week") {
      const [h, m] = d.at.split(":");
      return onChange("cron", {
        expression:
          d.at && d.days.length
            ? [+m, +h, "*", "*", d.days.join(",")].join(" ")
            : "",
      });
    }
    onChange("daily", { time: d.at, weekdays_only: d.mode === "work" });
  }
  return (
    <>
      <Flex wrap gap={8} align="center">
        执行频率
        <Radio.Group
          aria-label="频率类型"
          optionType="button"
          buttonStyle="solid"
          value={mode}
          onChange={(e) => edit({ mode: e.target.value })}
          options={[
            ...(live ? [{ value: "market", label: "交易时段" }] : []),
            { value: "daily", label: "每天" },
            { value: "work", label: "周一至周五" },
            { value: "week", label: "每周指定日" },
            { value: "interval", label: "固定间隔" },
            { value: "cron", label: "高级 Cron" },
          ]}
        />
        <Button
          type="link"
          onClick={() =>
            edit(
              live
                ? { mode: "market", step: 5 }
                : { mode: trading ? "work" : "daily", at: presets[plan.code] },
            )
          }
        >
          恢复推荐频率
        </Button>
      </Flex>
      <Flex wrap gap={8} align="center">
        {mode === "market" ? (
          <>
            盘中每
            <Select
              aria-label="盘中间隔"
              value={step}
              options={steps.map((value) => ({
                value,
                label: value + " 分钟",
              }))}
              onChange={(step) => edit({ step })}
            />
            执行一次
          </>
        ) : mode === "interval" ? (
          <>
            每
            <InputNumber
              aria-label="间隔数值"
              precision={0}
              min={unit === "hours" ? 1 : 15}
              max={unit === "hours" ? 168 : 1440}
              value={every}
              onChange={(v) =>
                edit({ every: v ?? (unit === "hours" ? 1 : 15) })
              }
            />
            <Select
              aria-label="间隔单位"
              value={unit}
              options={[
                { value: "minutes", label: "分钟" },
                { value: "hours", label: "小时" },
              ]}
              onChange={(unit) =>
                edit({ unit, every: unit === "minutes" ? 30 : 1 })
              }
            />
            {[15, 30, 1, 2, 4].map((n) => (
              <Button
                key={n}
                onClick={() =>
                  edit({ every: n, unit: n < 15 ? "hours" : "minutes" })
                }
              >
                {n}
                {n < 15 ? "小时" : "分钟"}
              </Button>
            ))}
          </>
        ) : mode === "cron" ? (
          <>
            <Input
              aria-label="Cron 表达式"
              style={{ width: 230 }}
              value={expression}
              onChange={(e) => edit({ expression: e.target.value })}
            />
            分 时 日 月 星期（0 为周日）
          </>
        ) : (
          <>
            {mode === "week" && (
              <Checkbox.Group
                options={weekdays}
                value={days}
                onChange={(days) => edit({ days })}
              />
            )}
            执行时间
            <Input
              type="time"
              aria-label="执行时间"
              style={{ width: 135 }}
              value={at}
              onChange={(e) => edit({ at: e.target.value })}
            />
            {mode === "week" && !days.length && "请选择星期"}
          </>
        )}
      </Flex>
      {live && (
        <Typography.Text type="secondary">
          仅交易日 09:30–11:30、13:00–15:00 采集，盘外触发跳过。集合竞价另在
          09:25 补采。
        </Typography.Text>
      )}
      {trading && (
        <Typography.Text type="secondary">
          休市日跳过采集。
          {plan.code === "capital" && "龙虎榜等数据另在 17:30、17:50 补采。"}
        </Typography.Text>
      )}
    </>
  );
}
