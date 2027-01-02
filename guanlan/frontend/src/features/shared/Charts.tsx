import { Empty } from "antd";
import "./charts.css";
export type Point = { label: string; value: number; link?: string };
/** 可键盘下钻的横条图，按绝对值缩放，正负数同时保留符号。 */
export function Bars({
  points,
  onPick,
  unit = "",
  signed = false,
}: {
  points: Point[];
  onPick?: (p: Point) => void;
  unit?: string;
  signed?: boolean;
}) {
  const scale = Math.max(...points.map((p) => Math.abs(p.value)), 0.001);
  return points.length ? (
    <div className="gl-bars">
      {points.map((p, i) => (
        <button key={i} disabled={!onPick} onClick={() => onPick?.(p)}>
          <span title={p.label}>{p.label}</span>
          <i>
            <b
              style={{
                width: (Math.abs(p.value) / scale) * 100 + "%",
                background: signed
                  ? p.value < 0
                    ? "#159780"
                    : "#db6257"
                  : "#417fca",
              }}
            />
          </i>
          <strong>
            {signed && p.value > 0 ? "+" : ""}
            {Number(p.value.toFixed(2)).toLocaleString()}
            {unit}
          </strong>
        </button>
      ))}
    </div>
  ) : (
    <Empty
      image={Empty.PRESENTED_IMAGE_SIMPLE}
      description="当前范围缺少有效数据"
    />
  );
}
export function sums<T>(
  rows: T[],
  key: (r: T) => string,
  amount: (r: T) => number,
) {
  const map = new Map<string, number>();
  for (const r of rows) {
    const k = key(r);
    map.set(k, (map.get(k) ?? 0) + amount(r));
  }
  return [...map]
    .map(([label, value]) => ({ label, value }))
    .sort((a, b) => b.value - a.value);
}
