import { ViewChoice } from "../features/stock/Sections";
import { useState } from "react";
import {
  Alert,
  Button,
  Empty,
  Input,
  Popconfirm,
  Select,
  Space,
  Table,
  Typography,
} from "antd";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { request } from "../api";

type Item = {
  provider: string;
  source_id: string;
  published: string;
  metadata: {
    title: string;
    dataset: string;
    url: string;
    institution?: string;
    analyst?: string;
    rating?: string;
    eps?: string;
    fiscal_year?: number;
  };
};
type Candidate = Item & { token: string };
type Version = Item & {
  id: number;
  status: string;
  enabled: boolean;
  pages: number | null;
  created_at: string;
  digest: string;
};
type Hit = {
  citation: string;
  location?: {
    line: number;
    section?: string;
    unit?: string;
    column?: number;
    header?: string;
    header_line?: number;
    row?: string;
  } | null;
  title: string;
  page_no: number;
  part: number;
  passage: string;
  id: number;
  published: string;
};
type Results = Record<"positive" | "risk" | "match", Hit[]>;
const labels: Record<string, string> = {
  ready: "已解析",
  partial: "部分页面待处理",
  pending: "待处理",
};
const sides: Record<keyof Results, string> = {
  positive: "正向线索",
  risk: "风险线索",
  match: "全部匹配",
};

function title(item: Item) {
  const m = item.metadata;
  return (
    <>
      <strong>{m.title}</strong>
      <br />
      <small>
        {[
          item.published,
          m.dataset,
          m.institution,
          m.analyst,
          m.rating,
          m.eps != null ? `${m.fiscal_year ?? ""} EPS ${m.eps}` : "",
          new URL(m.url).hostname,
        ]
          .filter(Boolean)
          .join(" · ")}
      </small>
    </>
  );
}

/** 单篇授权不随索引刷新自动续采。撤销、切换证券和来源变化时重新校验正文可见性。 */
export function Documents({ symbol }: { symbol: string }) {
  const client = useQueryClient();
  const base = "research/documents/" + encodeURIComponent(symbol);
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Shanghai",
  }).format(new Date());
  const [day, setDay] = useState(today);
  const [version, setVersion] = useState<number>();
  const [term, setTerm] = useState("");
  const [q, setQ] = useState("");
  const key = ["documents", symbol];
  const library = useQuery({
    queryKey: [...key, "library"],
    queryFn: () =>
      request<{ versions: Version[]; candidates: Candidate[] }>(base),
    gcTime: 0,
  });
  const versions = library.data?.versions ?? [];
  const enabled = versions.filter((v) => v.enabled);
  const canRead = Boolean(
    q &&
    day &&
    day <= today &&
    enabled.some((v) => !version || v.id === version),
  );
  const hits = useQuery({
    queryKey: [...key, "search", day, version, q],
    enabled: canRead,
    gcTime: 0,
    queryFn: () =>
      request<Results>(
        base +
          "/search?" +
          new URLSearchParams({
            as_of: day,
            q,
            ...(version ? { version: String(version) } : {}),
          }),
      ),
  });
  const results = hits.data;
  const action = useMutation({
    mutationFn: (item: Candidate | Version) =>
      "id" in item
        ? request(base + "/" + item.id, "DELETE")
        : request(base, "POST", { token: item.token }),
    onSuccess: async () => {
      setVersion(undefined);
      setQ("");
      client.removeQueries({ queryKey: [...key, "search"] });
      await library.refetch();
    },
  });
  const pending = action.isPending;
  const candidates = library.data?.candidates ?? [];
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <div className="gl-line">
        <strong>公告与研报原文</strong>
        <Button
          loading={library.isFetching}
          disabled={pending}
          onClick={() => client.invalidateQueries({ queryKey: key })}
        >
          刷新索引
        </Button>
      </div>
      <small>
        仅下载你确认有权使用的公开 PDF，每次一篇，最大 30
        MiB。撤权会删除本股该文档的所有版本和引用。
      </small>
      {(action.error || library.error || hits.error) && (
        <Alert
          type="error"
          message={(action.error || library.error || hits.error)?.message}
        />
      )}
      <ViewChoice
        label="原文范围"
        defaultActiveKey="library"
        items={[
          ...(/^(SH|SZ)\./.test(symbol)
            ? [
                {
                  key: "interactions",
                  label: "互动问答",
                  children: <Interactions symbol={symbol} today={today} />,
                },
              ]
            : []),
          {
            key: "library",
            label: `已入库（${versions.length}）`,
            children: (
              <Table<Version>
                size="small"
                loading={library.isLoading}
                rowKey="id"
                dataSource={versions}
                pagination={{ pageSize: 5, showSizeChanger: false }}
                scroll={{ x: 650 }}
                locale={{ emptyText: "尚未入库，请从候选原文中选择" }}
                columns={[
                  { title: "文档与发布日期", render: (_, r) => title(r) },
                  {
                    title: "版本与采集时间",
                    render: (_, r) => (
                      <>
                        <span title={r.digest}>
                          #{r.id} · {r.digest.slice(0, 10)}
                        </span>
                        <br />
                        <small>
                          {new Date(r.created_at).toLocaleString("zh-CN")}
                        </small>
                      </>
                    ),
                  },
                  {
                    title: "解析状态",
                    render: (_, r) =>
                      r.enabled
                        ? [
                            labels[r.status],
                            r.pages ? r.pages + " 页" : "",
                          ].join(" ")
                        : "来源已停用",
                  },
                  {
                    title: "操作",
                    render: (_, r) => (
                      <Space>
                        {r.enabled && (
                          <a href={`/api/v1/${base}/${r.id}`} download>
                            下载原件
                          </a>
                        )}
                        <Popconfirm
                          title="撤销该文档全部版本的授权？"
                          description={r.metadata.title}
                          okText="撤销并删除"
                          cancelText="取消"
                          onConfirm={() => action.mutate(r)}
                        >
                          <Button type="link" danger disabled={pending}>
                            撤权
                          </Button>
                        </Popconfirm>
                      </Space>
                    ),
                  },
                ]}
              />
            ),
          },
          {
            key: "candidates",
            label: `候选原文（${candidates.length}）`,
            children: (
              <Table<Candidate>
                size="small"
                rowKey="token"
                dataSource={candidates}
                pagination={{ pageSize: 6, showSizeChanger: false }}
                locale={{
                  emptyText: "请先采集该股的文件、事件索引、调研或研报预测",
                }}
                columns={[
                  { title: "可采集的公开原文", render: (_, r) => title(r) },
                  {
                    title: "操作",
                    width: 128,
                    render: (_, r) => (
                      <Popconfirm
                        title="确认有权下载并保存此原文？"
                        description={r.metadata.title}
                        okText="授权并采集"
                        cancelText="取消"
                        onConfirm={() => action.mutate(r)}
                      >
                        <Button
                          disabled={pending}
                          loading={pending && action.variables === r}
                        >
                          {versions.some(
                            (v) =>
                              v.provider === r.provider &&
                              v.source_id === r.source_id,
                          )
                            ? "检查更新"
                            : "采集 PDF"}
                        </Button>
                      </Popconfirm>
                    ),
                  },
                ]}
              />
            ),
          },
        ]}
      />
      {action.isSuccess && (
        <Alert
          type="success"
          message={
            !("id" in action.variables)
              ? "已核对原文，请在已入库列表查看版本与解析状态。"
              : "已撤销该文档授权。"
          }
        />
      )}
      <strong>检索原文证据</strong>
      <Space wrap>
        <label>
          发布截止日{" "}
          <Input
            type="date"
            value={day}
            max={today}
            onChange={(e) => setDay(e.target.value)}
            style={{ width: 160 }}
          />
        </label>
        <Select
          aria-label="原文版本"
          allowClear
          placeholder="每篇最新版本"
          style={{ width: 215 }}
          value={version}
          onChange={setVersion}
          options={enabled.map((v) => ({
            value: v.id,
            label: `#${v.id} ${v.metadata.title}`,
          }))}
        />
        <Input.Search
          aria-label="原文关键词"
          maxLength={100}
          value={term}
          onChange={(e) => {
            setTerm(e.target.value);
            setQ("");
          }}
          onSearch={(text) => setQ(text.trim())}
          loading={hits.isFetching}
          placeholder="输入关键词或粘贴引用"
          enterButton="检索"
        />
      </Space>
      <small>
        按发布日期筛选已入库版本。每组最多展示 10
        段，正反线索根据段落关键词归类，需结合上下文核对。
      </small>
      {(!day || day > today) && (
        <Alert type="warning" message="请选择不晚于今天的发布日期。" />
      )}
      {canRead &&
        !pending &&
        !hits.isFetching &&
        !library.isError &&
        !hits.isError &&
        results && (
          <div className="gl-charts">
            {(Object.keys(sides) as (keyof Results)[]).map((side) => (
              <section key={side}>
                <h4>{sides[side]}</h4>
                {results[side].length ? (
                  results[side].map((hit) => (
                    <article key={hit.citation}>
                      <Typography.Text copyable>{hit.citation}</Typography.Text>{" "}
                      <a href={`/api/v1/${base}/${hit.id}`} download>
                        {hit.title}
                      </a>{" "}
                      · 第 {hit.page_no} 页 · 第 {hit.part} 块
                      {hit.location && (
                        <div>
                          <small>
                            提取文本第 {hit.location.line} 行
                            {hit.location.section &&
                              " · " + hit.location.section}
                            {hit.location.unit &&
                              " · 单位提示 " + hit.location.unit}
                            {hit.location.column && (
                              <>
                                <br />
                                表头第 {hit.location.header_line} 行 · 第{" "}
                                {hit.location.column} 列（{hit.location.header}
                                ） · 行首 {hit.location.row}
                              </>
                            )}
                          </small>
                        </div>
                      )}
                      <Typography.Paragraph
                        style={{
                          whiteSpace: "pre-wrap",
                          overflowWrap: "anywhere",
                        }}
                      >
                        {hit.passage}
                      </Typography.Paragraph>
                    </article>
                  ))
                ) : (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description={"暂无" + sides[side]}
                  />
                )}
              </section>
            ))}
          </div>
        )}
    </Space>
  );
}

type Interaction = {
  id: number;
  provider: string;
  asked: string;
  question: string;
  answer: string | null;
  stamp: string | null;
  fetched_at: string;
};

/** 只在打开问答页签时查询，沿用原文库来源停用和退出时的缓存清理。 */
function Interactions({ symbol, today }: { symbol: string; today: string }) {
  const [day, setDay] = useState(today);
  const [term, setTerm] = useState("");
  const { data, isFetching, error } = useQuery({
    queryKey: ["documents", symbol, "interactions", day],
    queryFn: () =>
      request<Interaction[]>(
        "research/interactions/" + encodeURIComponent(symbol) + "?as_of=" + day,
      ),
    enabled: !!day && day <= today,
    gcTime: 0,
  });
  const q = term.trim().toLowerCase();
  const rows = (data ?? []).filter((r) =>
    [r.question, r.answer].some((t) => t?.toLowerCase().includes(q)),
  );
  const timeLabel = symbol.startsWith("SH.") ? "回答时间" : "更新时间";
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Space wrap>
        <label>
          问答截止日{" "}
          <Input
            type="date"
            value={day}
            max={today}
            onChange={(e) => setDay(e.target.value)}
            style={{ width: 160 }}
          />
        </label>
        <Input
          aria-label="搜索互动问答"
          allowClear
          placeholder="搜索问题或回答"
          value={term}
          onChange={(e) => setTerm(e.target.value)}
        />
      </Space>
      <small>
        本地最近 200 条提问，按入库时间和业务日期过滤。未能核实{timeLabel}
        或超出截止日时隐藏回答。
        {symbol.startsWith("SZ.") && "更新时间并非首次答复时间。"}
      </small>
      {!day || day > today ? (
        <Alert type="warning" message="请选择不晚于今天的截止日" />
      ) : error ? (
        <Alert type="error" message={error.message} />
      ) : (
        <Table<Interaction>
          loading={isFetching}
          size="small"
          rowKey="id"
          dataSource={rows}
          pagination={{ pageSize: 5, showSizeChanger: false }}
          locale={{
            emptyText: "未找到可见问答，请检查「财务与公司事件」中的互动问答及来源设置",
          }}
          columns={[
            {
              title: "提问与答复",
              render: (_, r) => (
                <div
                  style={{ overflowWrap: "anywhere", whiteSpace: "pre-wrap" }}
                >
                  <small>
                    {r.asked} 提问 · {r.provider} #{r.id} · 入库{" "}
                    {new Date(r.fetched_at).toLocaleString("zh-CN", {
                      timeZone: "Asia/Shanghai",
                    })}
                  </small>
                  <p>
                    <strong>{r.question}</strong>
                  </p>
                  {r.stamp && (
                    <small>
                      {timeLabel} {r.stamp}
                    </small>
                  )}
                  <p>{r.answer || "截止日无可见答复"}</p>
                </div>
              ),
            },
          ]}
        />
      )}
    </Space>
  );
}
