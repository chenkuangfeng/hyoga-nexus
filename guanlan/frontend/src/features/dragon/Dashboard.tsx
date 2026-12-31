import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { request } from "../../api";
import { Annotation, type Alias } from "./Annotation";
import { Performance, fiveDay, percent } from "./Performance";
import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Drawer,
  Flex,
  Input,
  Select,
  Segmented,
  Statistic,
  Table,
  Tag,
} from "antd";
import { usePanel, type Seat, type RecordSeat } from "../overview/data";
import { Bars, sums } from "../shared/Charts";

import { returning, clearReturn, visitStock } from "../stock/origin";
import { useEffect } from "react";
import { amount, RecentBuys } from "./StockEvidence";
/** 单一游资资料入口，切换市场时清空上一个市场的选中席位。 */
export function ProfilesPage() {
  const [market, setMarket] = useState(returning?.market ?? "SH");
  useEffect(clearReturn, []);
  return (
    <Card
      title="游资资料"
      extra={
        <Select
          aria-label="市场"
          value={market}
          onChange={setMarket}
          options={["SH", "SZ", "BJ"].map((value, i) => ({
            value,
            label: ["沪市", "深市", "北交所"][i],
          }))}
        />
      }
    >
      <Directory key={market} market={market} />
    </Card>
  );
}

function Directory({ market }: { market: string }) {
  const [day, onDay] = useState(returning?.end ?? ""),
    [window, setWindow] = useState(returning?.window ?? 20),
    [code, setCode] = useState<string | undefined>(
      returning?.code ?? undefined,
    ),
    [side, setSide] = useState(returning?.side ?? "全部"),
    [rows, setRows] = useState<Seat[]>(),
    [search, setSearch] = useState(returning?.search ?? ""),
    [mode, modeChange] = useState(returning?.mode ?? "全部席位");
  const setEntry = (r: RecordSeat) =>
    visitStock(r, { market, end: stamp, window, search, mode, side });
  const query = usePanel("profiles", market, day, window, true);
  const data = query.data,
    all = data?.seats ?? [],
    profiles = data?.profiles ?? [];
  const stamp = day || data?.day || "";
  const client = useQueryClient();
  const following = useQuery({
    queryKey: ["dragon", "following"],
    queryFn: () => request<string[]>("dragon/following"),
  });
  const favorites = following.data ?? [];
  const follow = useMutation({
    mutationFn: (code: string) =>
      request("dragon/following", "PUT", {
        code,
        enabled: !favorites.includes(code),
      }),
    onSuccess: () => following.refetch(),
  });
  const star = (key: string) => (
    <Button
      size="small"
      disabled={!following.data || follow.isPending}
      onClick={(e) => {
        e.stopPropagation();
        follow.mutate(key);
      }}
    >
      {favorites.includes(key) ? "取消关注" : "+ 关注"}
    </Button>
  );
  const listed = profiles.filter(
    (r) =>
      (mode === "全部席位" || favorites.includes(r.code)) &&
      [r.name, r.label, r.code].join(" ").includes(search.trim()),
  );
  const active = profiles.find((r) => r.code === code);
  const current = active?.code;
  const aliases = useQuery({
    queryKey: ["dragon", "aliases", stamp],
    enabled: !!stamp && !!code,
    queryFn: () =>
      request<Record<string, Alias>>("dragon/aliases?day=" + stamp),
  });
  const history = [...all, ...(data?.partial ?? [])]
    .filter((r) => r.code === code)
    .sort((a, b) => a.day.localeCompare(b.day));
  const changeDay = (v: string) => {
    onDay(v);
    setRows(undefined);
    setCode(undefined);
  };
  const matches = current ? all.filter((r) => r.code === current) : [];
  const sampled = history.filter((r) => r.streak != null);
  const common = new Set(
    matches.filter((r) => r.net > 0).map((r) => r.day + r.symbol),
  );
  const partners = all.filter(
    (r) =>
      r.code && r.code !== current && r.net > 0 && common.has(r.day + r.symbol),
  );
  const visible = history.filter(
    (r) =>
      side === "全部" ||
      (side === "净买"
        ? r.net != null && r.net > 0
        : r.net != null && r.net < 0),
  );

  const stocks = sums(
    matches,
    (r) => r.symbol,
    (r) => r.net / 1e4,
  );
  const chart = (label: string, pick: (s: Seat) => string, items = matches) => (
    <Card size="small" title={label}>
      <Bars
        signed
        unit=" 万"
        points={sums(items, pick, (r) => r.net / 1e4)
          .sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
          .slice(0, 7)}
        onPick={(p) => setRows(items.filter((r) => pick(r) === p.label))}
      />
    </Card>
  );
  const table = (items: RecordSeat[]) => (
    <Table<RecordSeat>
      size="small"
      scroll={{ x: 640 }}
      rowKey={(r) => r.day + r.symbol + r.name + r.code}
      pagination={{ pageSize: 8 }}
      dataSource={[...items].reverse()}
      columns={[
        {
          title: "日期",
          render: (_, r) => (
            <Button size="small" type="link" onClick={() => changeDay(r.day)}>
              {r.day}
            </Button>
          ),
        },
        {
          title: "证券",
          render: (_, r) => (
            <Button type="link" onClick={() => setEntry(r)}>
              {r.symbol}
            </Button>
          ),
        },
        { title: "营业部", render: (_, r) => r.name + " " + (r.label ?? "") },
        { title: "买入（万）", render: (_, r) => amount(r.buy) },
        { title: "卖出（万）", render: (_, r) => amount(r.sell) },
        { title: "净额（万）", render: (_, r) => amount(r.net) },
        { title: "原因", render: (_, r) => r.reasons.join("、") },
      ]}
    />
  );
  const details = (
    <>
      <Card size="small" loading={query.isLoading} title="可核验资金 · 万元">
        <div className="gl-stats">
          {Object.entries({
            涉及股票: stocks.length,
            披露数: matches.length,
            "买入（万）": matches.reduce((n, r) => n + r.buy, 0) / 1e4,
            "卖出（万）": matches.reduce((n, r) => n + r.sell, 0) / 1e4,
            "净额（万）": matches.reduce((n, r) => n + r.net, 0) / 1e4,
            净买次数: active?.buys ?? 0,
          }).map(([title, v]) => (
            <Statistic
              key={title}
              title={title}
              value={matches.length ? Number(v.toFixed(2)) : "—"}
            />
          ))}
        </div>
      </Card>
      <div className="gl-dash">
        <Card title="近期净额（万元）" size="small">
          <Bars
            signed
            points={sums(
              matches,
              (r) => r.day,
              (r) => r.net / 1e4,
            )
              .sort((a, b) => a.label.localeCompare(b.label))
              .slice(-7)}
            onPick={(p) => setRows(matches.filter((r) => r.day === p.label))}
          />
        </Card>
        {chart("个股资金博弈", (r) => r.symbol)}
        <Card size="small" title="上榜原因 · 按股票去重">
          <Bars
            points={[...new Set(matches.flatMap((r) => r.reasons))]
              .map((label) => ({
                label,
                value: new Set(
                  matches
                    .filter((r) => r.reasons.includes(label))
                    .map((r) => r.symbol),
                ).size,
              }))
              .sort((a, b) => b.value - a.value)
              .slice(0, 7)}
            onPick={(p) =>
              setRows(matches.filter((r) => r.reasons.includes(p.label)))
            }
          />
        </Card>
      </div>
      {code && (
        <>
          <Card size="small" title="交易风格 · 涨停样本" extra={current}>
            <Flex wrap gap={10}>
              {Object.entries({
                首板: sampled.filter((x) => x.streak === 1).length,
                接力: sampled.filter((x) => x.streak! > 1).length,
                "高换手 ≥20%": sampled.filter(
                  (x) => x.turnover != null && x.turnover >= 0.2,
                ).length,
                流通市值低于50亿: sampled.filter(
                  (x) => x.cap != null && x.cap < 5e9,
                ).length,
              }).map(([title, n]) => (
                <Tag key={title}>
                  {title}　{sampled.length ? n + " 次" : "样本不足"}
                </Tag>
              ))}
            </Flex>
            <p>
              窗口内有涨停池记录的交易日 {data?.pool_days ?? 0} 天，当前席位匹配{" "}
              {sampled.length} 条。含净买和净卖，未知字段不计次，标签可重叠。
            </p>
          </Card>
          <div className="gl-dash">
            {chart("共买席位 · 同日同股", (r) => r.name, partners)}
            {chart(
              "题材偏好 · 净额",
              (r) => r.theme || "未分类",
              matches.filter((r) => !!r.theme),
            )}
          </div>
        </>
      )}
      <Card
        title="最近参与记录"
        size="small"
        extra={
          <Segmented
            options={["全部", "净买", "净卖"]}
            value={side}
            onChange={setSide}
          />
        }
      >
        {table(visible)}
      </Card>
    </>
  );
  return (
    <Flex vertical gap={12}>
      <Flex align="center" wrap gap={12}>
        <Input
          aria-label="截至日期"
          type="date"
          style={{ width: 165 }}
          value={day}
          onChange={(e) => changeDay(e.target.value)}
        />
        <Button onClick={() => changeDay("")}>最新交易日</Button>
        <Tag>{data ? data.start + " 至 " + data.day : stamp || "无披露"}</Tag>
        <Segmented
          value={window}
          onChange={(v) => {
            setWindow(v);
            setRows(undefined);
          }}
          options={[5, 20, 60, 120, 250].map((value) => ({
            label: value + " 日",
            value,
          }))}
        />
        <Button
          type="primary"
          loading={query.isFetching}
          onClick={() => {
            setRows(undefined);
            void query.refetch();
          }}
        >
          刷新资料
        </Button>
        {data && (
          <small>
            计算于 {new Date(query.dataUpdatedAt).toLocaleTimeString()}
          </small>
        )}
      </Flex>
      {(following.error || follow.error) && (
        <Alert type="error" message="关注操作失败" />
      )}
      {data?.days != null && data.days < window && (
        <Alert
          type="warning"
          message={`日历仅覆盖 ${data.days} 天，评分按实际窗口计算`}
        />
      )}
      {query.error && (
        <Alert
          message={query.error.message}
          action={<Button onClick={() => query.refetch()}>重试</Button>}
        />
      )}
      {data?.latest && data.latest !== data.latest_trade && (
        <Alert
          type="info"
          message={
            "窗口内最后披露 " + data.latest + " · 最近开市 " + data.latest_trade
          }
        />
      )}
      <Card size="small" title="席位档案" loading={query.isLoading}>
        <Flex wrap gap={12}>
          <Segmented
            options={["全部席位", "我的关注"]}
            value={mode}
            onChange={modeChange}
          />
          <Input
            allowClear
            placeholder="搜索网名、营业部或席位代码"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ width: 250 }}
          />
        </Flex>
        <p>
          网名来自人工标注，营业部不等同于个人。胜率为净买后 5
          个交易日股价上涨的样本比例。活跃分满分 100，活跃日占比 50 分，覆盖 10
          股得满 30 分，20 条记录得满 20 分，均按比例计分。仅代表披露活跃程度。
        </p>
        <Table
          key={mode + search}
          size="small"
          rowKey="code"
          dataSource={listed}
          pagination={{ pageSize: 10, showSizeChanger: false }}
          scroll={{ x: 1210 }}
          onRow={(r) => ({
            onClick: () => {
              setSide("全部");
              setCode(r.code);
            },
            style: { cursor: "pointer" },
          })}
          columns={[
            {
              title: "游资网名",
              fixed: "left",
              width: 135,
              render: (_, r) => (
                <Button
                  type="link"
                  style={{
                    padding: 0,
                    maxWidth: "100%",
                    whiteSpace: "normal",
                    height: "auto",
                  }}
                >
                  {r.label || "待标注"}
                </Button>
              ),
            },
            {
              title: "所属营业部",
              width: 215,
              render: (_, r) => (
                <div>
                  {r.name}
                  <br />
                  <small>{r.code}</small>
                </div>
              ),
            },
            {
              title: "5 日胜率",
              sorter: (a, b) =>
                (fiveDay(a)?.positive ?? -1) - (fiveDay(b)?.positive ?? -1),
              render: (_, r) => (
                <>
                  {percent(fiveDay(r)?.positive)}
                  <br />
                  <small>{fiveDay(r)?.samples ?? 0} 个样本</small>
                </>
              ),
            },
            {
              title: "游资评分",
              sorter: (a, b) => a.score - b.score,
              render: (_, r) => <b style={{ color: "#3375cc" }}>{r.score}</b>,
            },
            {
              title: "游资风格",
              render: (_, r) => (
                <>
                  <Tag>{r.direction}</Tag>
                  {r.styles.map((t) => (
                    <Tag color="blue" key={t}>
                      {t}
                    </Tag>
                  ))}
                </>
              ),
            },
            { title: "活跃日", dataIndex: "active" },
            { title: "股票", dataIndex: "stocks" },
            { title: "记录", dataIndex: "count" },
            {
              title: "净买 / 可核验",
              render: (_, r) => r.buys + " / " + r.known,
            },
            { title: "最近上榜", dataIndex: "day" },
            { title: "关注", render: (_, r) => star(r.code) },
          ]}
        />
        {mode === "我的关注" &&
          favorites
            .filter(
              (k) => !profiles.some((r) => r.code === k) && k.includes(search),
            )
            .map((k) => (
              <p key={k}>
                {k} · 窗口无单日样本 {star(k)}
              </p>
            ))}
      </Card>
      <Drawer
        width={910}
        open={!!code}
        title={
          active
            ? [active.label || "待标注", active.name, active.code].join(" · ")
            : code
        }
        onClose={() => setCode(undefined)}
        extra={code && star(code)}
      >
        <Flex vertical gap={12}>
          {code && (
            <>
              <Flex gap={8} wrap>
                <Tag>
                  {data?.start} 至 {data?.day}
                </Tag>
                <Tag color="blue">活跃分 {active?.score ?? "—"}</Tag>
                {active?.styles.map((t) => (
                  <Tag color="blue" key={t}>
                    {t}
                  </Tag>
                ))}
                <Tag>{active?.direction ?? "无单日样本"}</Tag>
                <Tag>
                  可核验 {active?.known ?? 0} / {active?.count ?? 0}
                </Tag>
              </Flex>
              <details>
                <summary>风格判定依据</summary>
                至少 3 条可核验记录，净买或净卖占比达到 65%
                时标记偏向。净买且匹配涨停板型 {active?.boards ?? 0} 条，至少 3
                条且同一板型达到 65% 才标记偏好。至少 5
                条记录时，重复参与比例（1 − 股票数 / 记录数）达到 40%
                标记重复参与，至多 10% 标记多股分散。金额单位为万元。
              </details>

              {aliases.data && (
                <details>
                  <summary>
                    网名与标注依据 · {aliases.data[code]?.label || "添加标注"}
                  </summary>
                  <Annotation
                    key={code + stamp}
                    day={stamp}
                    code={code}
                    alias={aliases.data[code]}
                    reload={() => {
                      void aliases.refetch();
                      void client.invalidateQueries({
                        queryKey: ["workbench", "overview"],
                      });
                    }}
                  />
                </details>
              )}
            </>
          )}
          {active ? (
            <>
              <RecentBuys history={history} open={setEntry} />
              <Performance profile={active} />
              {details}
            </>
          ) : (
            <p>当前窗口无可评分的单日记录。</p>
          )}
        </Flex>
      </Drawer>
      <Drawer
        width={850}
        open={!!rows}
        title="席位披露明细"
        onClose={() => setRows(undefined)}
      >
        {table(rows ?? [])}
      </Drawer>
    </Flex>
  );
}
