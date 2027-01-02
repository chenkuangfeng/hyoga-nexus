import {
  Alert,
  Button,
  Flex,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { loadThemeSettings } from "../../theme";
import { request } from "../../api";
import { money, type Listing, type Radar, type Seat } from "./radar";

function flow(n: number | null) {
  const cn = loadThemeSettings().colorScheme === "cn";
  return (
    <span
      style={{ color: !n ? undefined : n > 0 === cn ? "#cf1322" : "#13855f" }}
    >
      {n != null && n > 0 ? "+" : ""}
      {money(n)}
    </span>
  );
}

function ranks(s: Seat, side: string) {
  return (
    [...new Set(s.details.filter((d) => d.side === side).map((d) => d.rank))]
      .sort((a, b) => a - b)
      .join("、") || "—"
  );
}

/** 仅切换抽屉的披露日期，不改变总览窗口。双榜席位保留双方名次。 */
export function ListingDetail({
  listing: r,
  select,
}: {
  listing: Listing;
  select: (r: Listing) => void;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const history = useQuery({
    queryKey: ["dragon", "listing-days", r.symbol],
    queryFn: () =>
      request<string[]>(
        "dragon/listing-days?symbol=" + encodeURIComponent(r.symbol),
      ),
  });
  const days = [...new Set([...(history.data ?? []), r.day])].sort();
  const index = days.indexOf(r.day);
  async function go(day: string) {
    setPending(true);
    setError("");
    try {
      const data = await request<Radar>(
        "dragon/radar?market=" +
          r.symbol.slice(0, 2) +
          "&day=" +
          day +
          "&start=" +
          day,
      );
      const row = data?.rows.find((x) => x.symbol === r.symbol && x.day === day);
      if (row) select(row);
      else setError("该日暂无上榜记录");
    } catch (e) {
      setError(e instanceof Error ? e.message : "上榜记录读取失败");
    } finally {
      setPending(false);
    }
  }
  const seats = r.seats
    .map((s, key) => {
      const buy = ranks(s, "buy"),
        sell = ranks(s, "sell");
      return {
        ...s,
        key,
        buyRank: buy,
        sellRank: sell,
        group: buy === "—" ? 2 : sell === "—" ? 0 : 1,
      };
    })
    .sort(
      (a, b) =>
        a.group - b.group ||
        parseInt(a.group === 2 ? a.sellRank : a.buyRank) -
          parseInt(b.group === 2 ? b.sellRank : b.buyRank),
    );
  return (
    <Flex vertical gap={14}>
      <Space.Compact>
        <Button
          disabled={pending || index <= 0}
          onClick={() => go(days[index - 1])}
        >
          上次上榜
        </Button>
        <Select
          aria-label="历史上榜日期"
          style={{ width: 148 }}
          value={r.day}
          loading={pending || history.isLoading}
          disabled={pending}
          options={days
            .slice()
            .reverse()
            .map((value) => ({ value, label: value }))}
          onChange={go}
        />
        <Button
          disabled={pending || index >= days.length - 1}
          onClick={() => go(days[index + 1])}
        >
          下次上榜
        </Button>
      </Space.Compact>
      {(error || history.error) && (
        <Alert type="error" message={error || history.error?.message} />
      )}
      <strong>{r.reasons.join("、")}</strong>
      <Flex wrap gap={12}>
        <Tag>{r.window}</Tag>买入 {money(r.buy)}　卖出 {money(r.sell)}　净流入{" "}
        {flow(r.net)}
      </Flex>
      <Table<(typeof seats)[number]>
        size="small"
        pagination={false}
        dataSource={seats}
        scroll={{ x: 735 }}
        columns={[
          {
            title: "榜单",
            width: 85,
            onCell: (s, i) => ({
              rowSpan:
                i && seats[i - 1].group === s.group
                  ? 0
                  : seats.filter((x) => x.group === s.group).length,
            }),
            render: (_, s) => ["买入榜", "买卖双榜", "卖出榜"][s.group],
          },
          {
            title: "席位 / 研究标注",
            width: 215,
            render: (_, s) => (
              <>
                {s.name} {s.code} {s.alias && <Tag>{s.alias}</Tag>}{" "}
                {s.window !== "单日" && <Tag>{s.window}</Tag>}
              </>
            ),
          },
          ...(["buy", "sell"] as const).map((side) => ({
            title: side === "buy" ? "买入" : "卖出",
            children: [
              {
                title: "排名",
                width: 55,
                dataIndex: side + "Rank",
                align: "right" as const,
              },
              {
                title: "金额",
                width: 95,
                align: "right" as const,
                render: (_: unknown, s: Seat) => money(s[side]),
              },
            ],
          })),
          {
            title: "净流入",
            align: "right",
            render: (_, s) =>
              flow(
                s.buy == null || s.sell == null
                  ? null
                  : Math.round((s.buy - s.sell) * 100) / 100,
              ),
          },
        ]}
      />
      <Typography.Text type="secondary">
        同一披露窗口按席位代码核对，匿名席位分别展示。金额缺失或冲突时不计算净流入。
      </Typography.Text>
    </Flex>
  );
}
