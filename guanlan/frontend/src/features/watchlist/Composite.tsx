import { useState, useEffect } from "react";
import {
  Alert,
  App,
  Button,
  Drawer,
  Flex,
  Input,
  Select,
  Table,
  Tag,
  Typography,
} from "antd";
import { useMutation, useQuery } from "@tanstack/react-query";
import { request, queryClient } from "../../api";
import { useWork } from "../shared/work";

type Score = {
  symbol: string;
  error?: string;
  total: number | null;
  coverage: number;
  scores: Record<string, number | null>;
  contributions: Record<string, number>;
  technical: string;
  missing?: string[];
};
/** 手动批量评分。勾选范围与用于百分位的市场样本池分开。 */
export function Composite({ symbols }: { symbols: string[] }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>综合评分</Button>
      <Drawer
        width={1100}
        title="自选综合评分 · v1"
        open={open}
        onClose={() => setOpen(false)}
      >
        {open && <Batch symbols={symbols} />}
      </Drawer>
    </>
  );
}
function Batch({ symbols }: { symbols: string[] }) {
  const [selected, setSelected] = useState<string[]>([]),
    [day, setDay] = useState(""),
    [id, setId] = useState<number>(),
    [version, setVersion] = useState<string>();
  const { list, run, details, options } = useWork<{
    items: Score[];
    warning: string | null;
  }>("score", id);
  const versions = useQuery({
    queryKey: ["score", "versions"],
    queryFn: () => request<{ version: string }[]>("scores/rules"),
  });
  const { message } = App.useApp();
  const submit = useMutation({
    mutationFn: (cancel: boolean) =>
      cancel
        ? request<{ id: number }>(
            "workbench/runs/" + run?.id + "/cancel",
            "POST",
          )
        : request<{ id: number }>("watchlist/composite/runs", "POST", {
            symbols: selected.length ? selected : null,
            day: day || null,
            technical: version,
          }),
    onSuccess: (r) => {
      setId(r?.id);
      list.refetch();
    },
    onError: (e) => message.error(e.message),
  });
  const result = details.data?.result;
  useEffect(() => {
    if (result)
      void queryClient.invalidateQueries({
        queryKey: ["workbench", "latest-scores"],
      });
  }, [result]);
  const incomplete =
    result?.items.filter(
      (r) => r.total == null && symbols.includes(r.symbol),
    ) ?? [];
  return (
    <Flex vertical gap={16}>
      <Typography.Text type="secondary">
        技术 25% · 基本面 25% · 估值 18.75% · 资金 18.75% · 风险
        12.5%。技术分必需，覆盖不足 70% 暂不出总分。
      </Typography.Text>
      <Flex gap={8} wrap>
        <Select
          mode="multiple"
          maxTagCount={3}
          style={{ minWidth: 240 }}
          value={selected}
          onChange={setSelected}
          placeholder={"全部自选 · " + symbols.length + " 只"}
          options={symbols.map((value) => ({ value }))}
        />
        <Input
          type="date"
          aria-label="评分日期"
          style={{ width: 165 }}
          value={day}
          onChange={(e) => setDay(e.target.value)}
        />
        <Select
          allowClear
          style={{ width: 180 }}
          placeholder="当前技术评分版本"
          value={version}
          onChange={setVersion}
          options={versions.data?.map((r) => ({ value: r.version }))}
        />
      </Flex>
      <Flex gap={10} wrap>
        <Button
          type="primary"
          loading={submit.isPending}
          disabled={!symbols.length}
          onClick={() => submit.mutate(false)}
        >
          计算 {selected.length || symbols.length} 只
        </Button>
        <Select
          placeholder="历史评分"
          style={{ width: 260 }}
          options={options}
          value={run?.id}
          onChange={setId}
        />
        {run && ["queued", "running"].includes(run.state) && (
          <Button onClick={() => submit.mutate(true)}>取消任务</Button>
        )}
        {!!incomplete.length && (
          <Button
            onClick={() => {
              setSelected(incomplete.map((r) => r.symbol));
              setDay(run?.day ?? "");
              setVersion(result?.items[0]?.technical);
            }}
          >
            选择未出分股票重试
          </Button>
        )}
        <Tag>AI 评分 · 待接入</Tag>
      </Flex>
      {(run?.problem || result?.warning || list.error) && (
        <Alert
          type="warning"
          message={run?.problem || result?.warning || list.error?.message}
        />
      )}
      <Table<Score>
        rowKey="symbol"
        size="small"
        scroll={{ x: 900 }}
        dataSource={result?.items}
        expandable={{
          expandedRowRender: (r) => (
            <div>
              {!!r.missing?.length && (
                <p>缺少有效输入或可比样本　{r.missing.join("、")}</p>
              )}
              技术版本 {r.technical}　各项贡献{" "}
              {Object.entries(r.contributions)
                .map(([k, v]) => k + " " + v)
                .join(" · ")}
            </div>
          ),
        }}
        columns={[
          { title: "证券", dataIndex: "symbol" },
          { title: "综合", render: (_, r) => r.error ?? r.total ?? "数据不足" },
          { title: "覆盖", render: (_, r) => r.coverage + "%" },
          ...["技术", "基本面", "估值", "资金", "风险"].map((k) => ({
            title: k,
            render: (_: unknown, r: Score) => r.scores[k] ?? "—",
          })),
          { title: "AI", render: () => "待接入" },
        ]}
      />
    </Flex>
  );
}
