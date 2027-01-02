import { seatAlias, seatType } from "./seatType";
import "./profile-table.css";
import type { ReactNode } from "react";
import { Button, Space, Tooltip, Typography, theme } from "antd";
import { ProTable } from "@ant-design/pro-components";
import type { Profile } from "../overview/data";
import { ListSummary } from "../shared/ListPage";
import { fiveDay, percent } from "./Performance";

type RankedProfile = Profile & { rank: number };

type Props = {
  profiles: RankedProfile[];
  loading: boolean;
  range: ReactNode;
  select: (code: string) => void;
  follow: (code: string) => ReactNode;
  refresh: () => void;
};

/** 席位目录只展示当前筛选结果，样本数与胜率使用相同的五日口径。 */
export function ProfileTable({
  profiles,
  loading,
  range,
  select,
  follow,
  refresh,
}: Props) {
  const { token } = theme.useToken();
  return (
    <ProTable<RankedProfile>
      cardProps={false}
      search={false}
      headerTitle={
        <ListSummary count={profiles.length} unit="个席位">
          {range}
        </ListSummary>
      }
      options={{ reload: refresh, density: true, setting: true }}
      loading={loading}
      size="small"
      rowKey="code"
      dataSource={profiles}
      pagination={{
        defaultPageSize: 10,
        hideOnSinglePage: true,
        showSizeChanger: false,
      }}
      scroll={{ x: "max-content" }}
      locale={{ emptyText: "当前条件下暂无席位记录" }}
      onRow={(r) => ({
        onClick: () => select(r.code),
        style: { cursor: "pointer" },
      })}
      columns={[
        {
          title: "活跃排名",
          dataIndex: "rank",
          width: 88,
          tooltip:
            "按活跃天数、覆盖股票数降序排列，同值按代码升序排列。搜索保留原排名。",
        },
        {
          title: "类型",
          key: "kind",
          width: 76,
          render: (_, r) => seatType(r.label, r.name) || "—",
        },
        {
          title: "游资名 / 机构简称",
          key: "label",
          fixed: "left",
          width: 166,
          tooltip: "名称来自公开名录或人工标注，营业部不等同于个人。",
          render: (_, r) => (
            <Button
              type="link"
              className="gl-seat-link"
              style={{
                color: token.colorPrimary,
                fontWeight: 600,
                maxWidth: 140,
              }}
              title={r.evidence || r.label || r.code}
              aria-label={seatAlias(r.label) || "待标注 " + r.code}
            >
              {seatAlias(r.label) || "待标注"}
              {r.automatic && (
                <Typography.Text type="secondary"> · 自动</Typography.Text>
              )}
            </Button>
          ),
        },
        {
          title: "游资评分",
          key: "score",
          width: 104,
          render: () => "—",
        },
        {
          title: "最近参与股票",
          key: "recent",
          width: 268,
          tooltip:
            "按日期倒序，每股保留最近一次，最多三只。方向按单日披露净额判断。",
          render: (_, r) =>
            r.recent?.length
              ? r.recent.map((stock) => (
                  <div key={stock.symbol}>
                    <Typography.Text type="secondary">
                      {stock.day.slice(5)}{" "}
                    </Typography.Text>
                    <a
                      href={"#/market/" + stock.symbol}
                      onClick={(e) => e.stopPropagation()}
                    >
                      {stock.name || "名称缺失"} {stock.symbol}
                    </a>{" "}
                    {stock.net == null
                      ? "—"
                      : stock.net > 0
                        ? "净买"
                        : stock.net < 0
                          ? "净卖"
                          : "持平"}
                  </div>
                ))
              : "—",
        },
        {
          title: "所属营业部",
          dataIndex: "name",
          width: 220,
          render: (_, r) => (
            <Space size={6}>
              <Tooltip title={r.name} trigger={["hover", "focus", "click"]}>
                <span className="gl-seat-name" tabIndex={0}>
                  {r.name}
                </span>
              </Tooltip>
              <Typography.Text type="secondary">{r.code}</Typography.Text>
            </Space>
          ),
        },
        {
          title: "5 日胜率",
          key: "rate",
          width: 146,
          align: "right",
          tooltip:
            "净买后 5 个交易日股价上涨的样本比例。未到期或缺行情的记录不计入分母。",
          sorter: (a, b) =>
            (fiveDay(a)?.positive ?? -1) - (fiveDay(b)?.positive ?? -1),
          render: (_, r) => (
            <Space size={6}>
              {percent(fiveDay(r)?.positive)}
              <Typography.Text type="secondary">
                {fiveDay(r)?.samples ?? 0} 个样本
              </Typography.Text>
            </Space>
          ),
        },
        {
          title: "交易风格",
          key: "styles",
          width: 104,
          render: () => "—",
        },
        { title: "活跃日", dataIndex: "active", align: "right" },
        { title: "股票", dataIndex: "stocks", align: "right" },
        { title: "记录", dataIndex: "count", align: "right" },
        {
          title: "净买 / 可核验",
          key: "buys",
          align: "right",
          render: (_, r) => r.buys + " / " + r.known,
        },
        { title: "最近上榜", dataIndex: "day", align: "right" },
        {
          title: "操作",
          key: "follow",
          align: "right",
          fixed: "right",
          width: 84,
          render: (_, r) => follow(r.code),
        },
      ]}
    />
  );
}
