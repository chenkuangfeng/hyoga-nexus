import { useRecognition } from "./Recognition";
import { seatType, seatTypes } from "./seatType";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { request } from "../../api";
import { Annotation, type Alias } from "./Annotation";
import { ListPage } from "../shared/ListPage";
import { InstitutionTable } from "./InstitutionTable";
import { ProfileTable } from "./ProfileTable";
import { SearchOutlined } from "@ant-design/icons";
import { Performance } from "./Performance";
import { useEffect, useState } from "react";
import dayjs from "dayjs";
import {
  Alert,
  Button,
  Card,
  Drawer,
  DatePicker,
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
import { amount, RecentBuys } from "./StockEvidence";
/** 单一席位分析入口，切换市场时清空上一个市场的选中席位。 */
export function ProfilesPage() {
  const [market, setMarket] = useState(returning?.market ?? "SH");
  useEffect(clearReturn, []);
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
  const recognition = useRecognition(
    { market, day: stamp, window },
    !data || query.isFetching || query.isError,
  );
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
  const [category, setCategory] = useState("全部类型");
  const institutions = mode === "机构席位";
  const hot = mode === "游资席位";
  const listed = profiles
    .filter((r) => {
      const type = seatType(r.label, r.name);
      if (hot) return type === "游资";
      if (institutions) return type === "机构";
      if (mode === "我的关注") return favorites.includes(r.code);
      return category === "全部类型" || type === category;
    })
    .sort(
      (a, b) =>
        b.active - a.active ||
        b.stocks - a.stocks ||
        a.code.localeCompare(b.code),
    )
    .map((r, i) => ({ ...r, rank: i + 1 }))
    .filter((r) => [r.name, r.label, r.code].join(" ").includes(search.trim()));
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
              {r.stock_name || "名称缺失"} {r.symbol}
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
        {chart(
          "个股资金博弈",
          (r) => (r.stock_name || "名称缺失") + " " + r.symbol,
        )}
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
          <Card size="small" title="涨停样本统计" extra={current}>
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
    <ListPage
      title="席位分析"
      actions={recognition.button}
      tabs={{
        activeKey: mode,
        onChange: (next) => {
          modeChange(next);
          setSearch("");
          setCategory("全部类型");
          setCode(undefined);
          setRows(undefined);
        },
        items: ["全部席位", "机构席位", "游资席位", "我的关注"].map((key) => ({
          key,
          label: key,
        })),
      }}
      filters={
        <>
          <Input
            className="gl-list-search"
            prefix={<SearchOutlined />}
            allowClear
            aria-label={institutions ? "搜索股票或席位" : "搜索席位"}
            placeholder={
              institutions
                ? "搜索股票或机构席位"
                : "搜索游资名、营业部或席位代码"
            }
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <Select
            aria-label="市场"
            className="gl-list-market"
            value={market}
            onChange={(value) => {
              setMarket(value);
              changeDay(day);
            }}
            options={["SH", "SZ", "BJ"].map((value, i) => ({
              value,
              label: ["沪市 SH", "深市 SZ", "北交所 BJ"][i],
            }))}
          />
          {mode === "全部席位" && (
            <Select
              aria-label="席位类型"
              style={{ width: 116 }}
              value={category}
              onChange={setCategory}
              options={["全部类型", ...seatTypes].map((value) => ({
                value,
                label: value,
              }))}
            />
          )}
          <DatePicker
            aria-label="截至日期"
            placeholder="最新交易日"
            format="YYYY-MM-DD"
            style={{ width: 154 }}
            value={day ? dayjs(day) : null}
            onChange={(value) => changeDay(value?.format("YYYY-MM-DD") ?? "")}
          />
          <Select
            aria-label="统计窗口"
            style={{ width: 116 }}
            value={window}
            onChange={(value) => {
              setWindow(value);
              setRows(undefined);
            }}
            options={[5, 20, 60, 120, 250].map((value) => ({
              label: "近 " + value + " 日",
              value,
            }))}
          />
        </>
      }
      onReset={() => {
        setCategory("全部类型");
        setSearch("");
        setMarket("SH");
        setWindow(20);
        changeDay("");
      }}
    >
      {recognition.feedback}
      {(following.error || follow.error) && (
        <Alert type="error" message="关注操作失败" />
      )}
      {data?.days != null && data.days < window && (
        <Alert
          type="warning"
          message={`日历仅覆盖 ${data.days} 天，统计按实际窗口计算`}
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
      {hot && (
        <Alert
          type="info"
          showIcon
          message="游资名来自公开名录或人工标注，仅代表营业部关联。同名不同代码独立排名，不能据此确认交易人身份。"
          action={
            <Button
              size="small"
              onClick={() => {
                modeChange("全部席位");
                setSearch("");
              }}
            >
              去标注
            </Button>
          }
        />
      )}
      {institutions && (
        <InstitutionTable
          rows={data?.institutions ?? []}
          days={data?.days ?? 0}
          search={search}
          loading={query.isFetching}
          refresh={() => void query.refetch()}
        />
      )}
      {(!institutions || listed.length > 0) && (
        <ProfileTable
          key={JSON.stringify([mode, category, search, market, window, day])}
          profiles={listed}
          loading={query.isFetching}
          range={
            data?.start && data.day ? (
              <span
                title={
                  "读取于 " + new Date(query.dataUpdatedAt).toLocaleTimeString()
                }
              >
                {data.start} 至 {data.day}
              </span>
            ) : null
          }
          select={(value) => {
            setSide("全部");
            setCode(value);
          }}
          follow={star}
          refresh={() => {
            setRows(undefined);
            void query.refetch();
          }}
        />
      )}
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
      <Drawer
        width="min(910px, 100vw)"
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
                <Tag>类型 {seatType(active?.label, active?.name) || "—"}</Tag>
                <Tag>活跃日 {active?.active ?? "—"}</Tag>
                <Tag>游资评分 —</Tag>
                <Tag>交易风格 —</Tag>
                <Tag>
                  可核验 {active?.known ?? 0} / {active?.count ?? 0}
                </Tag>
              </Flex>
              {active?.automatic && (
                <Alert
                  type="info"
                  showIcon
                  message="自动识别 · 研究参考"
                  description={active.evidence}
                />
              )}
              {aliases.data && (
                <details>
                  <summary>
                    {seatType(active?.label, active?.name) === "机构"
                      ? "机构简称"
                      : "游资名"}
                    与标注依据 · {aliases.data[code]?.label || "添加标注"}
                  </summary>
                  <Annotation
                    key={code + stamp + (aliases.data[code]?.label ?? "")}
                    day={stamp}
                    code={code}
                    alias={aliases.data[code]}
                    reload={() => {
                      void client.invalidateQueries({ queryKey: ["dragon"] });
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
            <p>当前窗口无单日记录。</p>
          )}
        </Flex>
      </Drawer>
      <Drawer
        width="min(850px, 100vw)"
        open={!!rows}
        title="席位披露明细"
        onClose={() => setRows(undefined)}
      >
        {table(rows ?? [])}
      </Drawer>
    </ListPage>
  );
}
