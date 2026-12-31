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
import { useWork, factors } from "../shared/work";

type Score = {
  symbol: string;
  error?: string;
  total: number | null;
  coverage: number;
  scores: Record<string, number | null>;
  parts: Record<string, number>;
  contributions: Record<string, number>;
  technical: string;
  missing?: string[];
  factors: Record<string, { direction: number; id: number }>;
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
    [ids, setIds] = useState<number[]>([]),
    [day, setDay] = useState(""),
    [id, setId] = useState<number>(),
    [version, setVersion] = useState<string>();
  const { list, run, details, experiments, options } = useWork<{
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
            factors: ids,
            bj: experiments.find((x) => x.id === ids[0])?.bj ?? true,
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
        技术 20% · 基本面 20% · 估值 15% · 资金 15% · 风险 10% · 量化
        20%。技术分必需，覆盖不足 70% 暂不出总分。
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
      <Select
        mode="multiple"
        maxCount={8}
        value={ids}
        onChange={setIds}
        placeholder="启用已检验的量化因子（可选，最多 8 项）"
        options={factors(experiments)}
      />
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
              setIds(
                Object.values(result?.items[0]?.factors ?? {}).map((x) => x.id),
              );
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
              <p>
                量化分位{" "}
                {Object.entries(r.parts)
                  .map(
                    ([k, v]) =>
                      k +
                      " #" +
                      r.factors[k].id +
                      (r.factors[k].direction > 0 ? " 正向 " : " 反向 ") +
                      v +
                      " · 贡献 " +
                      (v / Object.keys(r.parts).length).toFixed(2),
                  )
                  .join(" · ") || "无适用组合或样本不足"}
              </p>
            </div>
          ),
        }}
        columns={[
          { title: "证券", dataIndex: "symbol" },
          { title: "综合", render: (_, r) => r.error ?? r.total ?? "数据不足" },
          { title: "覆盖", render: (_, r) => r.coverage + "%" },
          ...["技术", "基本面", "估值", "资金", "风险", "量化"].map((k) => ({
            title: k,
            render: (_: unknown, r: Score) => r.scores[k] ?? "—",
          })),
          { title: "AI", render: () => "待接入" },
        ]}
      />
    </Flex>
  );
}
