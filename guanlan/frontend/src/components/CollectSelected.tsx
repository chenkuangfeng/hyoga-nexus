import { App, Button, Popconfirm, Select, Space } from "antd";
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { queryClient, request } from "../api";

/** 只提交当前列表仍可见的已选代码。龙虎榜多日上榜同一股票合并一次。 */
export function CollectSelected({
  origin,
  symbols,
  clear,
}: {
  origin: "dragon" | "watch";
  symbols: string[];
  clear: () => void;
}) {
  const { message } = App.useApp();
  const [years, setYears] = useState(1);
  const selected = [...new Set(symbols)];
  const collect = useMutation({
    mutationFn: () =>
      request<{ ids: number[] }>("selected-stocks/run", "POST", {
        origin,
        symbols: selected,
        years,
      }),
    onSuccess: (result) => {
      if (!result) return;
      message.success(
        `已提交 ${result.ids.length} 个数据集任务，可在任务中心查看`,
      );
      clear();
      for (const queryKey of [
        ["workspace"],
        ["schedule-logs"],
        ["collection", "plans"],
      ])
        void queryClient.invalidateQueries({ queryKey });
    },
    onError: (e: Error) => message.error(e.message),
  });
  if (!selected.length) return null;
  return (
    <Space wrap>
      已选 {selected.length} 只
      <Select
        aria-label="采集回溯年限"
        size="small"
        value={years}
        onChange={setYears}
        options={[1, 2, 3, 5, 10].map((value) => ({
          value,
          label: `近 ${value} 年`,
        }))}
      />
      <Popconfirm
        title={`采集所选 ${selected.length} 只股票的全部适用指标？`}
        description="按可用来源补采，可能产生较多接口请求。"
        onConfirm={() => collect.mutateAsync()}
      >
        <Button
          size="small"
          loading={collect.isPending}
          disabled={selected.length > 500}
        >
          采集全部指标
        </Button>
      </Popconfirm>
      {selected.length > 500 && "每次最多选择 500 只"}
      <Button type="link" size="small" onClick={clear}>
        取消选择
      </Button>
    </Space>
  );
}
