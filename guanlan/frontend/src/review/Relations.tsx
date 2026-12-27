import { useState } from "react";
import { Flex, Select, theme } from "antd";
import { Grid, Hint, type Report } from "./shared";

/** 以选定席位为中心，只绘制共同披露次数最多的八个邻居。表格保留完整边集合。 */
export function Relations({ r }: { r: Report }) {
  const { token } = theme.useToken();
  const [code, setCode] = useState(r.graph[0]?.a);
  const [pair, setPair] = useState("");
  const [direction, setDirection] = useState("全部");
  const names = new Map(r.profiles.map((p) => [p.code, p.name]));
  const links = r.graph
    .filter((e) => e.a === code || e.b === code)
    .map((e) => ({
      peer: e.a === code ? e.b : e.a,
      events: e.events.filter(
        (x) => direction === "全部" || x.direction === direction,
      ),
    }))
    .filter((e) => e.events.length)
    .sort((a, b) => b.events.length - a.events.length)
    .slice(0, 8);
  if (!code) return null;
  const selected = links.find((e) => e.peer === pair) ?? links[0];
  return (
    <Flex vertical gap="small">
      <Flex gap="small" wrap>
        <Select
          aria-label="中心席位"
          showSearch
          optionFilterProp="label"
          style={{ width: 230 }}
          value={code}
          options={Array.from(new Set(r.graph.flatMap((e) => [e.a, e.b]))).map(
            (value) => ({ value, label: value + " · " + names.get(value) }),
          )}
          onChange={setCode}
        />
        <Select
          aria-label="共现方向"
          style={{ width: 110 }}
          options={["全部", "同买", "同卖", "反向", "中性"].map((value) => ({
            value,
          }))}
          value={direction}
          onChange={setDirection}
        />
      </Flex>
      {selected ? (
        <>
          <svg
            role="group"
            aria-label="席位共现关系，选择邻居查看事件"
            viewBox="0 0 640 300"
            style={{ maxHeight: 340, width: "100%" }}
          >
            {links.map((e, i) => {
              const angle = (2 * Math.PI * i) / links.length;
              const x = 320 + 220 * Math.cos(angle),
                y = 150 + 122 * Math.sin(angle);
              return (
                <g
                  key={e.peer}
                  role="button"
                  tabIndex={0}
                  aria-label={e.peer + " " + e.events.length + " 次"}
                  style={{ cursor: "pointer" }}
                  onClick={() => setPair(e.peer)}
                  onKeyDown={(ev) => {
                    if (["Enter", " "].includes(ev.key)) {
                      ev.preventDefault();
                      setPair(e.peer);
                    }
                  }}
                >
                  <path
                    d={"M320 150 L" + x + " " + y}
                    stroke={
                      selected === e ? token.colorPrimary : token.colorBorder
                    }
                    strokeWidth={Math.min(6, 1 + Math.sqrt(e.events.length))}
                  />
                  <rect
                    x={x - 68}
                    y={y - 19}
                    width={136}
                    height={38}
                    rx={8}
                    fill={token.colorBgContainer}
                    stroke={
                      selected === e ? token.colorPrimary : token.colorBorder
                    }
                  />
                  <text
                    x={x}
                    y={y + 4}
                    fill={token.colorText}
                    textAnchor="middle"
                    fontSize={12}
                  >
                    {e.peer.slice(0, 13)} · {e.events.length}
                  </text>
                  <title>{names.get(e.peer)}</title>
                </g>
              );
            })}
            <rect
              x={251}
              y={128}
              rx={8}
              width={138}
              height={44}
              fill={token.colorPrimaryBg}
              stroke={token.colorPrimary}
            />
            <text x={320} y={155} fill={token.colorText} textAnchor="middle">
              {code.slice(0, 14)}
            </text>
          </svg>
          <Hint>
            {names.get(code)} × {names.get(selected.peer)} ·
            共现只表示同日同股披露
          </Hint>
          <Grid
            rows={selected.events}
            fields={{ day: "日期", symbol: "证券", direction: "方向" }}
          />
        </>
      ) : (
        <Hint>无匹配事件</Hint>
      )}
    </Flex>
  );
}

/** 同窗并列审阅两个席位，低样本指标只显示原值和分母。 */
export function Compare({ r }: { r: Report }) {
  const [codes, setCodes] = useState<string[]>([]);
  const chosen = codes.map((code) => r.profiles.find((p) => p.code === code));
  const [a, b] = chosen;
  return (
    <Flex vertical gap="small">
      <Select
        mode="multiple"
        maxCount={2}
        aria-label="席位对比"
        placeholder="选择两个席位比较风格"
        value={codes}
        onChange={setCodes}
        options={r.profiles.map((p) => ({
          value: p.code,
          label: p.name + " · " + p.code,
        }))}
        optionFilterProp="label"
      />
      {a && b && (
        <Grid
          rows={a.styles.map((s) => ({
            name: s.name,
            a: s.value,
            n: s.samples,
            b: b.styles.find((t) => t.name === s.name)?.value,
            m: b.styles.find((t) => t.name === s.name)?.samples,
          }))}
          fields={{
            name: "观察指标",
            a: a.code + "%",
            n: "有效数",
            b: b.code + "%",
            m: "有效数",
          }}
        />
      )}
    </Flex>
  );
}
