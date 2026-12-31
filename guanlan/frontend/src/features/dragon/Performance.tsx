import { Card, Table, Typography } from "antd";
import type { Profile, SeatPerformance } from "../overview/data";

export const percent = (value?: number | null) =>
  value == null ? "—" : (value * 100).toFixed(1) + "%";
export const fiveDay = (profile: Profile) =>
  profile.performance?.find((x) => x.period === 5);

/** 每个周期独立统计，未到期和缺失行情不进入胜率分母。 */
export function Performance({ profile }: { profile: Profile }) {
  return (
    <Card
      size="small"
      title="净买后表现"
      extra={"活跃 " + profile.active + " 日 · 净买 " + profile.buys + " 次"}
    >
      <Table<SeatPerformance>
        size="small"
        pagination={false}
        rowKey="period"
        dataSource={profile.performance}
        scroll={{ x: 530 }}
        columns={[
          { title: "观察期", render: (_, r) => "T+" + r.period },
          {
            title: "胜率",
            render: (_, r) => <strong>{percent(r.positive)}</strong>,
          },
          { title: "平均涨幅", render: (_, r) => percent(r.mean) },
          { title: "涨幅中位数", render: (_, r) => percent(r.median) },
          {
            title: "有效 / 到期",
            render: (_, r) => r.samples + " / " + r.eligible,
          },
        ]}
      />
      <Typography.Text type="secondary">
        以单日榜净买入披露为起点，统计随后 N
        个开市日累计涨幅大于零的比例。缺行情、未到期样本不计。该指标不代表席位实际盈亏。
      </Typography.Text>
    </Card>
  );
}
