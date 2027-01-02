import { FilterBar } from "../features/shared/PageFrame";
import { type LabSnapshot } from "./FactorLab";
import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  DatePicker,
  Empty,
  Flex,
  Select,
  Space,
  Tag,
  Typography,
} from "antd";
import { useQuery, useMutation } from "@tanstack/react-query";
import { request } from "../api";
import { Grid, show } from "../review/shared";

type Row = Record<string, unknown>;
type Entry = { day: string; edition: string; settlement: Row[] | null };
type Directory = {
  latest?: string | null;
  rows: Entry[];
  performance: Row[];
  llm: boolean;
};
type PickRow = {
  symbol: string;
  scenarios: Row[];
  cases: Row[];
  drivers?: Row;
  factors: Row;
  neighbors: Row;
};
type Snapshot = {
  auction?: Record<string, { gap: number; scenario: Row }>;
  settlement?: Row[];
  payload: LabSnapshot & {
    day: string;
    market: string;
    warnings: string[];
    selected: PickRow[];
    model: {
      name: string;
      reason?: string;
      fit?: number;
      calibration?: number;
    };
  };
};
const measures = {
  n: "有效样本",
  win: "盈利率（%）",
  gain: "均值（%）",
  risk: "亏损≥5%（%）",
};
const settled = {
  stock_label: "股票",
  status: "结算状态",
  gap: "开盘涨幅（%）",
  profit: "净收益（%）",
};
const pairs = (row: Row) =>
  Object.entries(row).map(([k, v]) => (
    <Tag key={k}>
      {k} {show(v)}
    </Tag>
  ));

function Report({
  snapshot,
  replay,
  query,
  llm,
}: {
  snapshot: Snapshot;
  replay: boolean;
  query: string;
  llm: boolean;
}) {
  const d = snapshot.payload;
  const explain = useMutation({
    mutationFn: () => request<string>("dragon/explain?" + query, "POST"),
  });
  return (
    <Space direction="vertical" style={{ width: "100%" }} size="middle">
      <Flex wrap gap={8}>
        <Tag color={replay ? "gold" : "blue"}>
          {replay ? "历史回放 · 含后续修订" : "已发布"}
        </Tag>
        <strong>
          {d.market} · {d.day}
        </strong>
        <Tag>{d.model.name}</Tag>
        {d.model.reason}
        {d.model.fit &&
          `训练 ${d.model.fit} 条 · 校准 ${d.model.calibration} 条`}
      </Flex>
      {d.warnings.length > 0 && (
        <Alert
          type="warning"
          showIcon
          message="暂停精选"
          description={d.warnings.join(" · ")}
        />
      )}
      <Typography.Paragraph type="secondary">
        T+1 开盘至 T+2 收盘，假设往返成本 0.25%。
        {d.model.fit
          ? "盈利概率经过校准，尾部风险为模型估计。"
          : "数值为近邻历史统计，未经概率校准。"}
        仅供研究。
      </Typography.Paragraph>
      <Grid
        rows={d.selected}
        fields={{
          stock_label: "股票",
          theme: "题材 / 行业",
          style: "形态",
          buyers: "净买席位",
          "estimate.win": "盈利（%）",
          "estimate.gain": "净收益（%）",
          "estimate.risk": "亏损≥5%（%）",
          score: "规则分",
        }}
        expand={(x) => (
          <Space direction="vertical" style={{ width: "100%" }}>
            <strong>因子原值 · 比例以小数表示</strong>
            <Flex wrap gap={6}>
              {pairs(x.factors)}
            </Flex>
            {x.drivers && <div>LightGBM 对数几率贡献 {pairs(x.drivers)}</div>}
            <div>
              近邻样本 {show(x.neighbors.n)} 条 · 盈利率 {show(x.neighbors.win)}
              %
            </div>
            {snapshot.auction?.[x.symbol] && (
              <div>
                竞价涨幅 {snapshot.auction[x.symbol].gap}% · 区间历史均值{" "}
                {show(snapshot.auction[x.symbol].scenario.gain)}%
              </div>
            )}
            <Grid
              rows={x.scenarios}
              fields={{ label: "开盘情景", ...measures }}
            />
            <Grid
              rows={x.cases}
              fields={{
                day: "相似日期",
                stock_label: "股票",
                style: "形态",
                gap: "开盘涨幅（%）",
                profit: "净收益（%）",
              }}
            />
          </Space>
        )}
      />
      {llm && !replay && d.selected.length > 0 && (
        <>
          <Button onClick={() => explain.mutate()} loading={explain.isPending}>
            本机模型解读
          </Button>
          {explain.isError && <Alert type="error" message="本机模型不可用" />}
          <p style={{ whiteSpace: "pre-wrap" }}>{explain.data}</p>
        </>
      )}
      {snapshot.settlement && (
        <Grid rows={snapshot.settlement} fields={settled} />
      )}
    </Space>
  );
}

/** 选择已发布版本或按日期只读回放。 */
export function DragonPage({
  active,
  review = false,
}: {
  active: boolean;
  review?: boolean;
}) {
  const [market, setMarket] = useState("SH");
  return (
    <MarketView
      key={market}
      review={review}
      active={active}
      market={market}
      setMarket={setMarket}
    />
  );
}
function MarketView({
  review,
  market,
  active,
  setMarket,
}: {
  market: string;
  active: boolean;
  review: boolean;
  setMarket: (market: string) => void;
}) {
  const [choice, setChoice] = useState("");
  const directory = useQuery({
    queryKey: ["dragon", market],
    enabled: active,
    queryFn: () => request<Directory>("dragon?market=" + market),
  });
  const rows = directory.data?.rows ?? [];
  const latest = directory.data?.latest;
  const key = (r: Entry) => r.day + " " + r.edition;
  const value =
    choice ||
    (review || !rows.length
      ? ""
      : key(
          rows.find((r) => r.day === rows[0].day && r.edition === "18:15") ??
            rows[0],
        ));
  const [day, edition] = value.split(" ");
  const query = new URLSearchParams({ market, day, edition }).toString();
  const result = useQuery({
    queryKey: ["dragon", query],
    enabled: active && !!value,
    queryFn: () => request<Snapshot>("dragon/report?" + query),
    retry: false,
  });
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <FilterBar label="历史研究报告">
        <Select
          aria-label="报告市场"
          style={{ width: 116 }}
          value={market}
          onChange={setMarket}
          options={["SH", "SZ", "BJ"].map((value, i) => ({
            value,
            label: ["沪市", "深市", "北交所"][i],
          }))}
        />
        <Select
          style={{ minWidth: 224 }}
          placeholder="选择已发布报告"
          value={edition === "replay" ? undefined : value || undefined}
          options={rows.map((r) => ({ value: key(r), label: key(r) }))}
          onChange={setChoice}
        />
        {!review && latest && (
          <Button type="primary" onClick={() => setChoice(latest + " replay")}>
            回放最新披露 · {latest}
          </Button>
        )}
        {!review && (
          <DatePicker
            placeholder="选择日期回放"
            value={null}
            onChange={(_, value) => value && setChoice(value + " replay")}
          />
        )}
        <Button
          loading={directory.isFetching || result.isFetching}
          onClick={() => {
            void directory.refetch();
            if (value) void result.refetch();
          }}
        >
          刷新
        </Button>
      </FilterBar>
      {(result.error || directory.error) && (
        <Alert
          type="error"
          message="读取失败，请检查迁移、服务和日期是否已到 18 点"
        />
      )}
      {!rows.length && !value && !directory.isFetching && (
        <Empty
          description={
            review
              ? "暂无已发布记录，回放不参与统计"
              : "暂无已发布报告，可选择日期回放本地数据。"
          }
        />
      )}
      {result.data && (
        <Report
          key={query}
          snapshot={result.data}
          replay={edition === "replay"}
          query={query}
          llm={!!directory.data?.llm}
        />
      )}
      {review && rows.length > 0 && (
        <>
          <Typography.Title level={5}>发布记录与验证</Typography.Title>
          <Grid
            rows={directory.data?.performance ?? []}
            fields={{
              group: "版本与方法",
              ...measures,
              excluded: "排除数",
              brier: "Brier 分数",
            }}
          />
          <Grid
            rows={rows}
            fields={{
              day: "交易日",
              edition: "版本",
              model: "方法",
              n: "入选",
              warnings: "缺口",
            }}
            action={(r) => (
              <Button type="link" onClick={() => setChoice(key(r))}>
                查看
              </Button>
            )}
            expand={(r) =>
              r.settlement ? (
                <Grid rows={r.settlement} fields={settled} />
              ) : (
                "无结算记录"
              )
            }
          />
        </>
      )}
    </Space>
  );
}
