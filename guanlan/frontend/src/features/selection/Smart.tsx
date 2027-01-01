import { PageFrame } from "../shared/PageFrame";
import { Tabs } from "antd";
import { SelectionPage } from "../../pages/SelectionPage";
import { ScreenerPage } from "../../screening/ScreenerPage";
import { Workflow } from "./Workflow";

/** 双策略与条件策略沿用原编辑器，验证引用统一实验队列。 */
export function Smart({
  open,
  active,
}: {
  open: (r: { symbol: string }) => void;
  active: boolean;
}) {
  return (
    <PageFrame title="智能选股">
      <Tabs
        size="small"
        className="gl-list-tabs"
        items={[
          { key: "flow", label: "流程配置", children: <Workflow /> },
          {
            key: "rules",
            label: "策略设计",
            children: (
              <Tabs
                type="card"
                items={[
                  {
                    key: "preset",
                    label: "双策略配置与预览",
                    children: (
                      <SelectionPage active={active} onOpenStock={open} />
                    ),
                  },
                  {
                    key: "custom",
                    label: "条件筛选",
                    children: (
                      <ScreenerPage active={active} onOpenStock={open} />
                    ),
                  },
                ]}
              />
            ),
          },
          { key: "runs", label: "运行记录", children: <Workflow history /> },
        ]}
      />
    </PageFrame>
  );
}
