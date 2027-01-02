import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Input, Select, Table, Typography } from "antd";
import { useState } from "react";
import { request } from "../../api";
import { datasetLabel } from "../../collection";
import { FilterBar } from "../shared/PageFrame";

interface Route {
  provider: string;
  name: string;
  dataset: string;
  market: string;
  configuration: string;
  checked_at?: string;
  check?: string;
  records?: number;
  invalid?: number;
  progress_issue?: string;
  first_day?: string;
  last_day?: string;
  attempts: number;
  received: number;
  failed: number;
  empty: number;
  error: string | null;
  job?: number;
  latest: string | null;
}

/** 只读取采集记录。配置、回退失败和实际返回分开呈现。 */
export function SourceAudit() {
  const query = useQuery({
    queryKey: ["collection", "source-audit"],
    queryFn: () => request<Route[]>("monitor/sources"),
  });
  const [source, setSource] = useState<string>(),
    [market, setMarket] = useState<string>(),
    [keyword, setKeyword] = useState(""),
    [state, setState] = useState<string>();
  const rows = query.data ?? [];
  const filters: Record<string, (r: Route) => boolean> = {
    缺必填项: (r) => !!r.invalid,
    进度异常: (r) => !!r.progress_issue,
    检查失败: (r) => r.check === "检查失败",
    未检查: (r) => !r.checked_at,
    无记录: (r) => r.check === "无记录",
    有失败: (r) => r.failed > 0,
    有空返回: (r) => r.empty > 0,
    有实收: (r) => r.received > 0,
    未见尝试: (r) => !r.attempts,
    配置需关注: (r) => r.configuration !== "已登记",
    计数不明: (r) => r.attempts > r.received + r.empty + r.failed,
  };
  const visible = rows.filter(
    (r) =>
      (!source || source === r.provider) &&
      (!market || market === r.market) &&
      (!state || filters[state](r)) &&
      (datasetLabel(r.dataset) + r.dataset).includes(keyword.trim()),
  );
  const checked = rows.find((r) => r.checked_at)?.checked_at;
  return (
    <>
      <FilterBar
        label="来源检查筛选"
        onReset={() => {
          setKeyword("");
          setSource(undefined);
          setMarket(undefined);
          setState(undefined);
        }}
      >
        <Input
          allowClear
          style={{ width: 180 }}
          aria-label="数据集名称"
          placeholder="搜索数据集"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
        />
        <Select
          allowClear
          showSearch
          optionFilterProp="label"
          style={{ width: 210 }}
          aria-label="数据来源"
          placeholder="全部来源"
          value={source}
          onChange={setSource}
          options={[...new Map(rows.map((r) => [r.provider, r.name]))].map(
            ([value, label]) => ({ value, label }),
          )}
        />
        <Select
          allowClear
          style={{ width: 120 }}
          aria-label="市场"
          placeholder="全部市场"
          value={market}
          onChange={setMarket}
          options={[...new Set(rows.map((r) => r.market))].map((value) => ({
            value,
            label: value,
          }))}
        />
        <Select
          allowClear
          style={{ width: 145 }}
          aria-label="采集证据"
          placeholder="全部记录"
          value={state}
          onChange={setState}
          options={Object.keys(filters).map((value) => ({
            value,
            label: value,
          }))}
        />
        <Button onClick={() => query.refetch()} loading={query.isFetching}>
          刷新
        </Button>
      </FilterBar>
      {query.error && <Alert type="error" message={query.error.message} />}
      <Typography.Paragraph type="secondary">
        共 {visible.length} 项 ·{" "}
        {checked
          ? "本地核查于 " +
            new Date(checked).toLocaleString("zh-CN", { hour12: false })
          : "尚未核查，请到计划任务执行数据质量检查"}
        。本地记录按当前入库来源统计，必填齐全只代表已有行符合必填要求。最近 100
        个已结束采集任务中保留的来源尝试次数。实收只统计能归属到该入口的非空返回。未见尝试或未报错均不能证明来源可用。
      </Typography.Paragraph>
      <Table<Route>
        size="small"
        loading={query.isLoading}
        dataSource={visible}
        rowKey={(r) => JSON.stringify([r.provider, r.dataset, r.market])}
        scroll={{ x: 1790 }}
        pagination={{ pageSize: 20, showSizeChanger: false }}
        columns={[
          {
            title: "数据集",
            dataIndex: "dataset",
            render: (v: string) => datasetLabel(v),
          },
          { title: "来源", dataIndex: "name" },
          { title: "市场", dataIndex: "market" },
          { title: "配置", dataIndex: "configuration" },
          { title: "本地核查", render: (_, r) => r.progress_issue || (r.check ?? "未检查") },
          {
            title: "本地行数",
            align: "right",
            render: (_, r) =>
              r.records?.toLocaleString() ?? (r.check === "无记录" ? "0" : "—"),
          },
          {
            title: "缺必填项行数",
            align: "right",
            render: (_, r) => r.invalid?.toLocaleString() ?? "—",
          },
          { title: "首日", render: (_, r) => r.first_day ?? "—" },
          { title: "末日", render: (_, r) => r.last_day ?? "—" },
          ...(["尝试", "实收", "空返回", "失败", "计数不明"] as const).map(
            (title, i) => ({
              title,
              align: "right" as const,
              render: (_: unknown, r: Route) =>
                [
                  r.attempts,
                  r.received,
                  r.empty,
                  r.failed,
                  r.attempts - r.received - r.failed - r.empty,
                ][i],
            }),
          ),
          { title: "最近错误", render: (_, r) => r.error ?? "—" },
          { title: "最近任务", render: (_, r) => (r.job ? "#" + r.job : "—") },
          {
            title: "结束时间",
            render: (_, r) =>
              r.latest
                ? new Date(r.latest).toLocaleString("zh-CN", { hour12: false })
                : "—",
          },
        ]}
      />
    </>
  );
}
