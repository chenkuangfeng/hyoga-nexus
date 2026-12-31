import { Tabs } from "antd";
import { DragonPage } from "../../pages/DragonPage";
import { QuantPage } from "./QuantPage";

export { modules } from "./modules";
/** 共用任务与报告视图，事件研究保留专用样本和既有回放。 */
export function Research({ page }: { page: string }) {
  const event = page === "history" || page === "event";
  const key =
    page === "history" ? "backtests" : page === "event" ? "lab" : page;
  const common = <QuantPage page={key} />;
  if (!["backtests", "lab"].includes(key)) return common;
  return (
    <Tabs
      defaultActiveKey={event ? "event" : "common"}
      items={[
        { key: "common", label: "普通量化", children: common },
        {
          key: "event",
          label: "龙虎榜事件",
          children: (
            <DragonPage active section={key === "lab" ? "lab" : "history"} />
          ),
        },
      ]}
    />
  );
}
