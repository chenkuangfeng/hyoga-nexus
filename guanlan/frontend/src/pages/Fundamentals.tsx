import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Alert, Empty, Input, Select, Spin, Table } from "antd";
import { request } from "../api";
import type { CollectedFact } from "../types";

type Row = CollectedFact & {
  rule_version?: string | null;
  conversion?: {
    method: string;
    samples?: number;
    rate?: string;
    amounts?: Record<string, string>;
  };
};
interface Snapshot {
  status: string;
  missing_filing_dates?: Record<string, number>;
  currency: string;
  valuation: Record<
    string,
    { value: string | null; percentile: number | null; samples: number }
  >;
  reports: Record<string, Row[]>;
  history: Row[];
  events: Record<string, Row[]>;
}
const methods: Record<string, string> = {
  original: "原币",
  closing: "期末汇率",
  observed_mean: "期间实收日均汇率",
  missing_fx: "缺少汇率",
  missing_metadata: "缺少币种或起始日",
};
const labels: Record<string, string> = {
  currency: "币种",
  standard: "会计准则",
  filing_date: "披露日",
  published_at: "发布时间",
  start_date: "起始日",
  period: "期间",
  report_period: "报告期",
  report_type: "报告类型",
};

/** 只在进入页签时请求，切换标的或日期后不复用旧截面。 */
export function Fundamentals({
  symbol,
  fields,
}: {
  symbol: string;
  fields: Record<string, Record<string, [string, string, string]>>;
}) {
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Shanghai",
  }).format(new Date());
  const [day, setDay] = useState(today);
  const [period, setPeriod] = useState("");
  const [dataset, setDataset] = useState("利润表");
  const valid = !!day && day <= today && period <= day;
  const { data, isFetching, isError } = useQuery({
    queryKey: ["fundamentals", symbol, day, period],
    enabled: valid,
    queryFn: () =>
      request<Snapshot>(
        `research/fundamentals/${encodeURIComponent(symbol)}?as_of=${day}${period ? "&report_period=" + period : ""}`,
      ),
  });
  const groups: Record<string, Row[]> = data
    ? { ...data.reports, 估值: data.history, ...data.events }
    : {};
  const rows = groups[dataset] ?? [];
  const label = (key: string) =>
    fields[dataset]?.[key]?.[0] ?? labels[key] ?? key;
  return (
    <>
      <div className="gl-line">
        <label>
          截止日{" "}
          <Input
            type="date"
            value={day}
            max={today}
            onChange={(e) => setDay(e.target.value)}
            style={{ width: 160 }}
          />
        </label>
        <label>
          报告期（可选）{" "}
          <Input
            type="date"
            value={period}
            max={day}
            onChange={(e) => setPeriod(e.target.value)}
            style={{ width: 160 }}
          />
        </label>
      </div>
      <p>
        按上海时间日终筛选，今天仅含已入库记录。报告期仅筛选财报与指标。已覆盖的旧版本无法还原。
      </p>
      {!valid ? (
        <Alert
          type="warning"
          message="请选择不晚于今天的截止日，报告期不能晚于截止日。"
        />
      ) : isFetching ? (
        <Spin />
      ) : isError || !data ? (
        <Alert type="error" message="无法读取本地基本面" />
      ) : (
        <>
          <div className="gl-line">
            <Select
              aria-label="基本面数据集"
              style={{ width: 190 }}
              value={dataset}
              onChange={setDataset}
              options={Object.entries(groups).map(([name, items]) => ({
                value: name,
                label: name + " · " + items.length,
              }))}
            />
            {Object.entries(data.valuation).map(([key, v]) => (
              <span key={key}>
                {key.toUpperCase()} {v.value ?? "—"} · 分位{" "}
                {v.percentile == null ? "—" : v.percentile + "%"}（{v.samples}{" "}
                日）
              </span>
            ))}
          </div>
          <p>
            分位按最近至多 1250
            条估值中同来源、同口径的正值计算。金额保留原币，折算列使用{" "}
            {data.currency}。
          </p>
          {data.missing_filing_dates?.[dataset] && (
            <Alert
              type="warning"
              message={`已排除 ${data.missing_filing_dates[dataset]} 条缺少披露日期的记录，原始值可在个股专题中查看。`}
            />
          )}
          {data.status === "period_not_disclosed" &&
            !data.missing_filing_dates?.[dataset] && (
              <Alert type="info" message="本地未见该期披露，未补零或插值。" />
            )}
          {rows.length ? (
            <Table<Row>
              size="small"
              rowKey="id"
              dataSource={rows}
              scroll={{ x: 780 }}
              pagination={{ pageSize: 8, showSizeChanger: false }}
              columns={[
                { title: "业务日期", dataIndex: "business_date", width: 115 },
                {
                  title: "披露数据",
                  render: (_, row) =>
                    Object.entries(row.body)
                      .filter(
                        ([k, v]) =>
                          ![
                            "security_id",
                            "report_id",
                            "document_id",
                            "event_id",
                          ].includes(k) &&
                          v != null &&
                          typeof v !== "object",
                      )
                      .map(([k, v]) => (
                        <div key={k}>
                          {label(k)}　{String(v)}
                        </div>
                      )),
                },
                ...(dataset === "股东增减持"
                  ? [
                      {
                        title: "减持规则",
                        render: (_: unknown, row: Row) =>
                          (row.rule_version ?? "未匹配") + " · 待核验",
                      },
                    ]
                  : []),
                ...(rows.some((r) => r.conversion)
                  ? [
                      {
                        title: "折算（" + data.currency + "）",
                        render: (_: unknown, { conversion: c }: Row) =>
                          c && (
                            <>
                              {methods[c.method]}{" "}
                              {c.samples && (
                                <small>
                                  {Number(c.rate).toFixed(6)} · {c.samples} 日
                                </small>
                              )}
                              {Object.entries(c.amounts ?? {}).map(([k, v]) => (
                                <div key={k}>
                                  {label(k)}　
                                  {Number(v).toLocaleString("zh-CN", {
                                    maximumFractionDigits: 4,
                                  })}
                                </div>
                              ))}
                            </>
                          ),
                      },
                    ]
                  : []),
                {
                  title: "来源与入库时间",
                  render: (_, row) => (
                    <>
                      {row.provider}
                      <br />
                      {row.fetched_at}
                    </>
                  ),
                },
              ]}
            />
          ) : (
            <Empty description={"截至所选日期暂无本地" + dataset + "数据"} />
          )}
        </>
      )}
    </>
  );
}
