import { seatAlias, seatType } from "./seatType";
import "./profile-table.css";
import type { ReactNode } from "react";
import { Button, Table, Typography } from "antd";
import type { Profile } from "../overview/data";
import { fiveDay, percent } from "./Performance";

type RankedProfile = Profile & { rank: number };

/** 当前页跟随席位代码。翻页直接选中该页首行，搜索后保留分组排名。 */
export function ProfileTable({
  profiles,
  rateOrder,
  onSort,
  loading,
  current,
  select,
  follow,
}: {
  profiles: RankedProfile[];
  rateOrder: "ascend" | "descend" | null;
  onSort: (order: "ascend" | "descend" | null) => void;
  loading: boolean;
  current?: string;
  select: (code: string, preview?: boolean) => void;
  follow: (code: string) => ReactNode;
}) {
  const size = 8;
  const index = profiles.findIndex((r) => r.code === current);
  return (
    <Table<RankedProfile>
      loading={loading}
      size="small"
      rowKey="code"
      onChange={(_, __, sorter, extra) => {
        if (extra.action === "sort" && !Array.isArray(sorter))
          onSort(sorter.order ?? null);
      }}
      tableLayout="fixed"
      dataSource={profiles}
      pagination={{
        current: Math.floor(Math.max(0, index) / size) + 1,
        pageSize: size,
        size: "small",
        showLessItems: true,
        hideOnSinglePage: true,
        showSizeChanger: false,
        onChange: (page) => select(profiles[(page - 1) * size].code, false),
      }}
      locale={{ emptyText: "当前条件下暂无席位记录" }}
      rowClassName={(r) => (r.code === current ? "seat-selected" : "")}
      onRow={(r) => ({
        onClick: () => select(r.code),
        style: { cursor: "pointer" },
      })}
      columns={[
        {
          title: "排名",
          dataIndex: "rank",
          width: 42,
          align: "center",
          responsive: ["sm"],
        },
        {
          title: "席位 / 营业部",
          render: (_, r) => {
            const alias = seatAlias(r.label);
            const name = alias || r.name || r.code;
            return (
              <>
                <div className="seat-title">
                  <Button
                    aria-pressed={current === r.code}
                    type="link"
                    className="seat-name"
                    title={name}
                  >
                    {name}
                  </Button>
                  <Typography.Text type="secondary">
                    {seatType(r.label, r.name)}
                  </Typography.Text>
                </div>
                <div className="seat-sub" title={r.name}>
                  {r.code} · {alias ? r.name : "待标注"}
                </div>
              </>
            );
          },
        },
        {
          title: "活跃日",
          dataIndex: "active",
          align: "right",
          width: 55,
          responsive: ["sm"],
        },
        {
          title: "5日胜率",
          key: "rate",
          sorter: true,
          sortOrder: rateOrder,
          width: 89,
          align: "right",
          render: (_, r) => (
            <>
              {percent(fiveDay(r)?.positive)}
              <div className="seat-sub">{fiveDay(r)?.samples ?? 0} 个样本</div>
            </>
          ),
        },
        {
          title: "关注",
          width: 80,
          align: "center",
          render: (_, r) => follow(r.code),
        },
      ]}
    />
  );
}
