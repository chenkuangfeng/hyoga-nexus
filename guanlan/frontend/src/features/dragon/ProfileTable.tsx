import "./profile-table.css";
import type { ReactNode } from "react";
import { Button, Space, Tag, Tooltip, Typography, theme } from "antd";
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
            "当前分组按活跃分降序，同分依次比较活跃日、覆盖股票数和代码。搜索保留原排名。",
        },
        {
          title: "席位别名",
          key: "label",
          fixed: "left",
          width: 124,
          tooltip: "网名来自人工标注，营业部不等同于个人。",
          render: (_, r) => (
            <Button
              type="link"
              className="gl-seat-link"
              style={{
                color: token.colorPrimary,
                fontWeight: 600,
                maxWidth: 140,
              }}
              title={r.label ?? r.code}
              aria-label={r.label || "待标注 " + r.code}
            >
              {r.label || "待标注"}
            </Button>
          ),
        },
        {
          title: "活跃分",
          dataIndex: "score",
          width: 84,
          align: "right",
          tooltip:
            "满分 100。活跃日占比计 50 分，覆盖 10 只股票得满 30 分，20 条记录得满 20 分，均按比例计分。仅代表披露活跃程度。",
          sorter: (a, b) => a.score - b.score,
          render: (_, r) => <strong>{r.score}</strong>,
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
          render: (_, r) => (
            <>
              <Tag>{r.direction}</Tag>
              {r.styles.map((t) => (
                <Tag
                  style={{
                    color: token.colorPrimary,
                    background: token.colorPrimaryBg,
                    borderColor: token.colorPrimaryBorder,
                  }}
                  key={t}
                >
                  {t}
                </Tag>
              ))}
            </>
          ),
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
