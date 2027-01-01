import { PageFrame } from "../shared/PageFrame";
import { useState } from "react";
import { Alert, Card, Flex, Select, Statistic, Button } from "antd";
import { useQuery } from "@tanstack/react-query";
import { request } from "../../api";
import { Results, type Pick } from "./Results";
import { Bars } from "../shared/Charts";
import { DragonPage } from "../../pages/DragonPage";
type Release = {
  id: number;
  day: string;
  items: Pick[];
  normal_returns: Record<string, number | null> | null;
  short_returns: Record<string, number | null> | null;
};
/** 按冻结标签独立统计。平盘在分母内，未到期和缺价不算亏损。 */
export function Picks() {
  const [tab, setTab] = useState("当日推荐"),
    [date, setDate] = useState<string>();
  const q = useQuery({
    queryKey: ["workbench", "picks"],
    queryFn: () => request<Release[]>("picks"),
  });
  const releases = q.data ?? [];
  const history = tab === "历史推荐";
  const rows = releases
    .filter((x) => history || x.day === (date ?? releases[0]?.day))
    .flatMap((x) =>
      x.items
        .filter((r) => !r.excluded)
        .map((r) => ({
          ...r,
          day: x.day,
          gain: (r.horizon === 3 ? x.short_returns : x.normal_returns)?.[
            r.symbol
          ],
        })),
    );
  return (
    <PageFrame
      title="每日精选"
      actions={
        tab !== "龙虎榜原始报告" && (
          <Button loading={q.isFetching} onClick={() => q.refetch()}>
            刷新
          </Button>
        )
      }
      tabs={{
        activeKey: tab,
        onChange: setTab,
        items: ["当日推荐", "历史推荐", "龙虎榜原始报告"].map((key) => ({
          key,
          label: key,
        })),
      }}
      filters={
        tab === "当日推荐" && (
          <Select
            aria-label="已发布交易日"
            style={{ width: 175 }}
            value={date ?? releases[0]?.day}
            placeholder="已发布交易日"
            onChange={setDate}
            options={releases.map((x) => ({ value: x.day }))}
          />
        )
      }
    >
      <Flex vertical gap={16}>
        {tab === "龙虎榜原始报告" ? (
          <DragonPage active />
        ) : (
          <>
            {q.error && <Alert message={q.error.message} />}
            {history && (
              <Flex gap={16} wrap>
                {[5, 3].map((n) => {
                  const all = rows.filter((x) => x.horizon === n),
                    valid = all.flatMap((x) =>
                      x.gain == null ? [] : [x.gain],
                    ),
                    wins = valid.filter((x) => x > 0).length;
                  return (
                    <Card key={n} style={{ flex: 1 }}>
                      <Statistic
                        title={
                          (n === 3 ? "龙虎榜 T+3" : "普通量化 T+5") + " 胜率"
                        }
                        value={
                          valid.length
                            ? ((100 * wins) / valid.length).toFixed(1) + "%"
                            : "暂无已结算样本"
                        }
                      />
                      {wins} 胜 / {valid.length} 已结算 · 待结算{" "}
                      {all.filter((x) => x.gain === undefined).length} · 缺价{" "}
                      {all.filter((x) => x.gain === null).length} · 平均收益{" "}
                      {valid.length
                        ? (
                            (100 * valid.reduce((a, b) => a + b, 0)) /
                            valid.length
                          ).toFixed(2) + "%"
                        : "—"}
                      <Bars
                        unit="%"
                        points={[...new Set(all.map((x) => x.day!))]
                          .flatMap((label) => {
                            const gains = all.filter(
                              (x) => x.day === label && x.gain != null,
                            );
                            return gains.length
                              ? [
                                  {
                                    label,
                                    value:
                                      (100 *
                                        gains.filter((x) => x.gain! > 0)
                                          .length) /
                                      gains.length,
                                  },
                                ]
                              : [];
                          })
                          .slice(0, 7)}
                        onPick={(p) => {
                          setDate(p.label);
                          setTab("当日推荐");
                        }}
                      />
                    </Card>
                  );
                })}
              </Flex>
            )}
            <Card
              loading={q.isLoading}
              title={history ? "最近 250 个发布日" : "最终名单"}
              extra={<a href="#/selection">配置智能选股</a>}
            >
              {!releases.length && (
                <Alert message="尚无正式发布的流程结果，试跑和历史回放不计入胜率。" />
              )}
              <Results rows={rows} />
            </Card>
          </>
        )}
      </Flex>
    </PageFrame>
  );
}
