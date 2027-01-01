import { Grid, Tabs } from "antd";
import type { ReactNode } from "react";

/** 量化同级模块采用受控页签。窄屏时操作区独占一行，给页签留出滚动空间。 */
export function ModuleTabs({
  labels,
  active,
  onChange,
  actions,
  children,
  className,
}: {
  labels: Record<string, string>;
  active: string;
  onChange: (key: string) => void;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const wide = Grid.useBreakpoint().md;
  return (
    <>
      {!wide && actions}
      <Tabs
        size="small"
        className={["gl-list-tabs", className].filter(Boolean).join(" ")}
        activeKey={active}
        onChange={onChange}
        destroyOnHidden
        tabBarExtraContent={wide ? actions : undefined}
        items={Object.entries(labels).map(([key, label]) => ({
          key,
          label,
          children: key === active ? children : null,
        }))}
      />
    </>
  );
}
