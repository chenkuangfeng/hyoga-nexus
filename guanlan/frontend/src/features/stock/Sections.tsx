import { useState, type ReactNode } from "react";

type View = { key: string; label?: ReactNode; children?: ReactNode };

/** 专题共用侧栏目录，窄屏时目录横向滚动。只渲染选中专题，避免后台查询。 */
export function Sections({
  items,
  label,
  active,
  onChange,
}: {
  items: View[];
  label: string;
  active?: string;
  onChange?: (key: string) => void;
}) {
  const [choice, setChoice] = useState<string>();
  const selected =
    items.find((item) => item.key === (active ?? choice)) ?? items[0];
  return (
    <div className="stock-sections">
      <nav aria-label={label}>
        {items.map((item) => (
          <button
            key={item.key}
            type="button"
            aria-current={item === selected ? "page" : undefined}
            onClick={() => {
              setChoice(item.key);
              onChange?.(item.key);
            }}
          >
            {item.label ?? item.key}
          </button>
        ))}
      </nav>
      <div className="stock-section-content">{selected?.children}</div>
    </div>
  );
}

/** 专题内的局部视图切换，不再创建第二层标签面板。 */
export function ViewChoice({
  items,
  activeKey,
  defaultActiveKey,
  onChange,
  label,
}: {
  items: View[];
  activeKey?: string;
  defaultActiveKey?: string;
  onChange?: (key: string) => void;
  label: string;
}) {
  const [key, setKey] = useState(defaultActiveKey);
  const selected = items.find((v) => v.key === (activeKey ?? key)) ?? items[0];
  return (
    <>
      <div className="stock-choices" role="group" aria-label={label}>
        {items.map((v) => (
          <button
            key={v.key}
            type="button"
            aria-pressed={v === selected}
            onClick={() => {
              setKey(v.key);
              onChange?.(v.key);
            }}
          >
            {v.label ?? v.key}
          </button>
        ))}
      </div>
      {selected?.children}
    </>
  );
}
