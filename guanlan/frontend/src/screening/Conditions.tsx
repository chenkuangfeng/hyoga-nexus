import { Button, InputNumber, Select, Space, Typography } from "antd";
import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import {
  type Metric,
  type Rule,
  type Screen,
  type Logic,
  type Op,
  operations,
  rule,
} from "./model";

const pairs = ["above", "below", "cross_up", "cross_down"];
const windows = ["multiple", "high", "low"];
function LogicSelect({
  value,
  change,
  label,
}: {
  value: Logic;
  change: (v: Logic) => void;
  label: string;
}) {
  return (
    <Select
      aria-label={label}
      value={value}
      onChange={change}
      options={[
        { label: "全部满足 AND", value: "all" },
        { label: "任一满足 OR", value: "any" },
      ]}
      style={{ width: 150 }}
    />
  );
}

/** 切换指标或运算符时重置不兼容的右侧参数，防止提交隐藏条件。 */
function Condition({
  r,
  metrics,
  onChange,
}: {
  r: Rule;
  metrics: Metric[];
  onChange: (r: Rule) => void;
}) {
  const m = metrics.find((x) => x.key === r.field)!;
  const peers = metrics.filter(
    (x) => x.key !== m.key && x.daily === m.daily && x.unit === m.unit,
  );
  const change = (patch: Partial<Rule>) => onChange({ ...r, ...patch });
  const ops = Object.entries(operations).filter(
    ([op]) =>
      (!pairs.includes(op) || peers.length > 0) &&
      (m.daily || !["cross_up", "cross_down", ...windows].includes(op)) &&
      (op !== "multiple" || m.key === "volume"),
  );
  const groupOptions = Array.from(new Set(metrics.map((x) => x.category))).map(
    (category) => ({
      label: category,
      options: metrics
        .filter((x) => x.category === category)
        .map((x) => ({ label: x.label, value: x.key })),
    }),
  );
  const number = (key: "value" | "upper", label: string) => (
    <InputNumber
      aria-label={label}
      style={{ width: 84 }}
      value={r[key]}
      onChange={(v) => change({ [key]: v ?? 0 })}
      min={r.op === "top" || r.op === "multiple" ? 0.01 : undefined}
      max={r.op === "top" ? 100 : undefined}
    />
  );
  return (
    <>
      <Select
        aria-label="筛选指标"
        className="sc-metric"
        showSearch
        optionFilterProp="label"
        value={r.field}
        options={groupOptions}
        onChange={(v) => onChange(rule(v))}
      />
      <Select
        aria-label="比较方式"
        className={r.op === "multiple" ? "sc-wide" : undefined}
        value={r.op}
        options={ops.map(([value, label]) => ({ value, label }))}
        onChange={(op: Op) =>
          onChange(
            rule(
              r.field,
              op,
              op === "top" ? 10 : op === "multiple" ? 2 : 0,
              pairs.includes(op) ? peers[0].key : undefined,
              windows.includes(op) ? 5 : 1,
            ),
          )
        }
      />
      {pairs.includes(r.op) ? (
        <Select
          aria-label="对比指标"
          value={r.other}

          options={peers.map((x) => ({ value: x.key, label: x.label }))}
          onChange={(other) => change({ other })}
        />
      ) : (
        !["high", "low"].includes(r.op) && (
          <Space
            className={r.op === "between" ? "sc-wide" : undefined}
            size={4}
            wrap
          >
            {number("value", "比较值")}
            {r.op === "between" && <>至 {number("upper", "区间上限")}</>}
            {r.op === "top" ? "%" : r.op === "multiple" ? "倍" : m.unit}
          </Space>
        )
      )}
      {m.daily && r.op !== "top" && (
        <Space className="sc-wide" size={5}>
          {windows.includes(r.op) ? (
            r.op === "multiple" ? (
              "前"
            ) : (
              "近"
            )
          ) : (
            <Select
              aria-label="时间条件"
              style={{ width: 105 }}
              value={r.mode}
              options={[
                { label: "连续", value: "all" },
                { label: "近期出现", value: "any" },
              ]}
              onChange={(mode) => change({ mode })}
            />
          )}
          <InputNumber
            aria-label="交易日数"
            style={{ width: 78 }}
            value={r.days}
            min={["high", "low"].includes(r.op) ? 2 : 1}
            max={250}
            precision={0}
            onChange={(v) => change({ days: v ?? 1 })}
          />{" "}
          日
        </Space>
      )}
    </>
  );
}

/** 组间和组内独立控制全部或任一，最多六组，每组十二个条件。 */
export function Conditions({
  spec,
  metrics,
  change,
}: {
  spec: Screen;
  metrics: Metric[];
  change: (s: Screen) => void;
}) {
  const blocks = spec.blocks;
  return (
    <>
      <div className="sc-flex">
        <Space>
          <strong>筛选条件</strong>
          <Typography.Text type="secondary">
            {blocks.reduce((n, b) => n + b.rules.length, 0)} 项
          </Typography.Text>
        </Space>
        {blocks.length > 1 && (
          <Space>
            组间关系{" "}
            <LogicSelect
              label="组间关系"
              value={spec.logic}
              change={(logic) => change({ ...spec, logic })}
            />
          </Space>
        )}
      </div>
      {blocks.map((b, i) => {
        const update = (rules: Rule[], logic = b.logic) =>
          change({
            ...spec,
            blocks: blocks.map((v, k) => (k === i ? { rules, logic } : v)),
          });
        return (
          <details open key={i}>
            <summary>
              条件组 {i + 1} · {b.rules.length} 项
            </summary>
            <div className="sc-flex">
              <Space wrap>
                <LogicSelect
                  label={"组内关系" + (i + 1)}
                  value={b.logic}
                  change={(logic) => update(b.rules, logic)}
                />
              </Space>
              {blocks.length > 1 && (
                <Button
                  danger
                  type="text"
                  onClick={() =>
                    change({
                      ...spec,
                      blocks: blocks.filter((_, j) => j !== i),
                    })
                  }
                >
                  移除组
                </Button>
              )}
            </div>
            {b.rules.map((r, j) => (
              <div className="sc-rule" key={j}>
                <span className="sc-num">{j + 1}</span>
                <Condition
                  r={r}
                  metrics={metrics}
                  onChange={(next) =>
                    update(b.rules.map((v, k) => (k === j ? next : v)))
                  }
                />
                <Button
                  className="sc-delete"
                  type="text"
                  aria-label={"删除条件" + (j + 1)}
                  disabled={b.rules.length === 1}
                  icon={<DeleteOutlined />}
                  onClick={() => update(b.rules.filter((_, k) => k !== j))}
                />
              </div>
            ))}
            <Button
              type="link"
              disabled={b.rules.length >= 12}
              icon={<PlusOutlined />}
              onClick={() => update([...b.rules, rule()])}
            >
              添加条件
            </Button>
          </details>
        );
      })}
      <Button
        type="dashed"
        disabled={blocks.length >= 6}
        icon={<PlusOutlined />}
        onClick={() =>
          change({
            ...spec,
            blocks: [...blocks, { logic: "all", rules: [rule()] }],
          })
        }
      >
        添加条件组
      </Button>
    </>
  );
}
