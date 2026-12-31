import { Checkbox, Tooltip } from "antd";
import type { Feature } from "./featureCatalog";
/** 行列交点直接对应已注册的特征编号，列标题可批量切换。 */
export function FeatureMatrix({
  items,
  chosen,
  change,
}: {
  items: Feature[];
  chosen: Set<string>;
  change: (ids: string[], mode: string) => void;
}) {
  const rows = Array.from(new Set(items.map((x) => x.family)));
  const windows = Array.from(new Set(items.map((x) => x.period!))).sort(
    (a, b) => a - b,
  );
  const lag = items[0]?.category === "历史量价";
  function check(group: Feature[], name: string) {
    const count = group.filter((x) => chosen.has(x.id)).length;
    return (
      <Checkbox
        aria-label={name}
        checked={count === group.length}
        indeterminate={count > 0 && count < group.length}
        onChange={(e) =>
          change(
            group.map((x) => x.id),
            e.target.checked ? "追加" : "排除",
          )
        }
      />
    );
  }
  return (
    <table className="ft-matrix">
      <thead>
        <tr>
          <th>{lag ? "字段 / 滞后" : "指标 / 窗口"}</th>
          {windows.map((n) => (
            <th key={n}>
              {n}日<br />
              {check(
                items.filter((x) => x.period === n),
                n + "日整列",
              )}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => {
          const row = items.filter((x) => x.family === r);
          return (
            <tr key={r}>
              <th>
                {check(row, r + "整行")} {r}
                <small>{row[0].description.split(/[，。]/)[0]}</small>
              </th>
              {windows.map((n) => {
                const cell = row.find((x) => x.period === n);
                return (
                  <td key={n}>
                    {cell ? (
                      <Tooltip title={cell.description + " · " + cell.formula}>
                        <span>{check([cell], cell.id)}</span>
                      </Tooltip>
                    ) : (
                      "—"
                    )}
                  </td>
                );
              })}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
