import { providerName } from "./providers";
import { createRoot } from "react-dom/client";
import { useState } from "react";
import {
  App,
  Button,
  ConfigProvider,
  Form,
  Input,
  Modal,
  Popconfirm,
  Segmented,
  Spin,
  Table,
  Tag,
} from "antd";
import zhCN from "antd/locale/zh_CN";
import {
  PlusOutlined,
  LogoutOutlined,
  PlayCircleOutlined,
  UnorderedListOutlined,
  SettingOutlined,
  HistoryOutlined,
  StockOutlined,
} from "@ant-design/icons";
import {
  QueryClient,
  QueryClientProvider,
  useMutation,
  useQuery,
} from "@tanstack/react-query";
import "./style.css";
import { Market } from "./Market";

type Pool = {
  id: number;
  name: string;
  mode: "deep" | "light";
  symbols: string[];
};
type Job = {
  id: number;
  kind: string;
  created: string;
  state: string;
  progress: number;
  result:
    | {
        mode: string;
        symbol: string;
        years: number;
        written?: number;
        attempts?: { provider: string; error: string | null }[];
        error?: string;
      }[]
    | null;
  error: string | null;
};
type Data = {
  pools: Pool[];
  jobs: Job[];
  credentials: string[];
  audit: { at: string; action: string }[];
};
const states: Record<string, string> = {
  queued: "排队中",
  running: "运行中",
  succeeded: "已完成",
  failed: "失败",
  partial: "部分完成",
  cancelled: "已取消",
};
const titles = ["股票清单", "计划任务", "凭据与审计", "清单行情"];
const client = new QueryClient({
  defaultOptions: { queries: { retry: false } },
});

/** 只向同源服务发请求。服务端会话失效后立即清除个人数据。 */
async function request(path: string, method = "GET", payload?: unknown) {
  const r = await fetch("/api/v1/" + path, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-Guanlan": "1",
      ...(path === "jobs" || path === "daily-sync"
        ? { "Idempotency-Key": crypto.randomUUID() }
        : {}),
    },
    body: JSON.stringify(payload),
  });
  if (r.status === 401 && path !== "login") {
    client.removeQueries({ queryKey: ["market"] });
    client.setQueryData(["workspace"], null);
    return null;
  }
  const body = await r.json();
  if (!r.ok)
    throw new Error(
      (
        {
          busy_or_empty: "请先添加股票或等待当前同步结束",
          invalid_login: "密码错误或尚未初始化账号",
          duplicate_pool: "该清单名称已存在",
          invalid_input: "请检查名称和证券代码格式",
          missing_master_key: "服务端未配置主密钥",
          not_active: "任务状态已变化",
        } as Record<string, string>
      )[body.detail] ?? "服务暂不可用",
    );
  return body;
}
function Brand() {
  return (
    <strong>
      <svg width="38" height="38" viewBox="0 0 40 40" aria-hidden>
        <rect width="40" height="40" rx="12" fill="#087c72" />
        <path
          d="M6 21Q11 12 18 19T34 15M6 28Q11 19 18 26T34 22"
          stroke="white"
          strokeWidth="3"
          fill="none"
        />
      </svg>
      观澜 <small>GUANLAN</small>
    </strong>
  );
}

/** 个人工作台只展示真实清单和持久化任务，不填充演示行情。 */
function Workspace() {
  const [page, setPage] = useState(0);
  const [modal, open] = useState("");
  const { message } = App.useApp();
  const { data, isPending, isError, refetch } = useQuery<Data | null>({
    queryKey: ["workspace"],
    queryFn: () => request("workspace"),
    refetchInterval: (q) =>
      q.state.data?.jobs.some((j) => ["queued", "running"].includes(j.state))
        ? 1500
        : q.state.data
          ? 30000
          : false,
  });
  const mutation = useMutation({
    mutationFn: ({
      path,
      body,
      method,
    }: {
      path: string;
      body?: unknown;
      method?: string;
    }) => request(path, method || "POST", body),
    onError: (e) => message.error(e.message),
    onSuccess: (_, v) => {
      open("");
      if (v.path === "logout") {
        client.clear();
        setPage(0);
        location.reload();
        return;
      }
      if (v.path === "jobs" || v.path === "daily-sync") setPage(1);
      void client.invalidateQueries({ queryKey: ["market"] });
      void refetch();
    },
  });
  const busy = mutation.isPending;
  const send = (path: string, body?: unknown, method?: string) =>
    mutation.mutate({ path, body, method });
  if (isPending)
    return (
      <main>
        <Spin />
      </main>
    );
  if (isError)
    return (
      <main>
        <Button onClick={() => refetch()}>连接失败，重新连接</Button>
      </main>
    );
  if (!data)
    return (
      <main className="login">
        <section>
          <Brand />
          <h1>登录个人工作台</h1>
          <Form layout="vertical" onFinish={(v) => send("login", v)}>
            <Form.Item
              label="工作台密码"
              name="password"
              rules={[{ required: true }]}
            >
              <Input.Password autoComplete="current-password" size="large" />
            </Form.Item>
            <Button
              loading={busy}
              size="large"
              block
              type="primary"
              htmlType="submit"
            >
              登录
            </Button>
          </Form>
        </section>
      </main>
    );
  const stats = [
    ["清单数量", data.pools.length],
    ["精养清单", data.pools.filter((p) => p.mode === "deep").length],
    ["覆盖股票", new Set(data.pools.flatMap((p) => p.symbols)).size],
  ];
  return (
    <div className="shell">
      <aside>
        <Brand />
        <nav>
          {titles.map((t, i) => (
            <Button
              key={t}
              type="text"
              className={i === page ? "active" : ""}
              icon={
                [
                  <UnorderedListOutlined />,
                  <HistoryOutlined />,
                  <SettingOutlined />,
                  <StockOutlined />,
                ][i]
              }
              onClick={() => setPage(i)}
            >
              {t}
            </Button>
          ))}
        </nav>
        <Button
          icon={<LogoutOutlined />}
          type="text"
          onClick={() => send("logout")}
        >
          退出登录
        </Button>
      </aside>
      <article>
        <header>
          <div>
            <small>个人研究工作台</small>
            <h1>{titles[page]}</h1>
          </div>
          {page === 0 ? (
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={() => open("pool")}
            >
              新建清单
            </Button>
          ) : page === 2 ? (
            <Button onClick={() => open("key")}>保存凭据</Button>
          ) : null}
        </header>
        {page === 0 && (
          <>
            <section className="stats">
              {stats.map(([t, n]) => (
                <div key={t}>
                  {t}
                  <b>{n}</b>
                </div>
              ))}
            </section>
            <section>
              <header>
                <h2>我的清单</h2>
                <Button
                  icon={<PlayCircleOutlined />}
                  loading={busy}
                  disabled={!data.pools.length}
                  onClick={() => send("jobs")}
                >
                  生成采集计划
                </Button>
              </header>
              <p>计划只做本地预览。到「清单行情」可同步日线。</p>
              <Table
                scroll={{ x: 460 }}
                pagination={false}
                rowKey="id"
                dataSource={data.pools}
                locale={{ emptyText: "新建第一份清单，添加你关注的股票" }}
                columns={[
                  { title: "名称", dataIndex: "name" },
                  {
                    title: "模板",
                    render: (_, p) => (
                      <Tag color={p.mode === "deep" ? "cyan" : "blue"}>
                        {p.mode === "deep" ? "精养 · 10 年" : "轻养 · 3 年"}
                      </Tag>
                    ),
                  },
                  { title: "证券代码", render: (_, p) => p.symbols.join("、") },
                  {
                    title: "操作",
                    render: (_, p) => (
                      <Popconfirm
                        title="删除这份清单？历史计划将保留。"
                        onConfirm={() =>
                          send("pools/" + p.id, undefined, "DELETE")
                        }
                      >
                        <Button type="link" danger>
                          删除
                        </Button>
                      </Popconfirm>
                    ),
                  },
                ]}
              />
            </section>
          </>
        )}
        {page === 3 && <Market read={request} send={send} busy={busy} />}
        {page === 1 && (
          <section>
            <h2>计划与日线同步</h2>
            <p>显示最近 30 次任务。点击展开查看提交时的清单合并结果。</p>
            <Table
              scroll={{ x: 450 }}
              rowKey="id"
              dataSource={data.jobs}
              expandable={{
                expandedRowRender: (j) =>
                  j.result?.map((s) => (
                    <p key={s.symbol}>
                      {s.symbol} · {s.years} 年日线{" "}
                      {s.written != null
                        ? " · 新增或修订 " + s.written + " 条"
                        : ""}{" "}
                      {!!s.attempts?.length && (
                        <small>
                          {" "}
                          ·{" "}
                          {[
                            ...new Set(
                              s.attempts.map(
                                (a) =>
                                  providerName(a.provider) +
                                  (a.error ? "（" + a.error + "）" : ""),
                              ),
                            ),
                          ].join("、")}{" "}
                        </small>
                      )}
                      {(s.error &&
                        (
                          {
                            rate_limited: "请求受限",
                            network_error: "网络异常",
                            scope_changed: "清单已变化",
                            no_data: "该区间未返回数据",
                          } as Record<string, string>
                        )[s.error]) ||
                        s.error}
                    </p>
                  )) ?? j.error,
                rowExpandable: (j) => !!(j.result || j.error),
              }}
              columns={[
                { title: "编号", dataIndex: "id" },
                {
                  title: "类型",
                  render: (_, j) =>
                    j.kind === "daily" ? "日线同步" : "计划预览",
                },
                {
                  title: "提交时间",
                  render: (_, j) => new Date(j.created).toLocaleString(),
                },
                { title: "状态", render: (_, j) => states[j.state] },
                { title: "进度", render: (_, j) => j.progress + "%" },
                {
                  title: "操作",
                  render: (_, j) =>
                    ["queued", "running"].includes(j.state) && (
                      <Button onClick={() => send("jobs/" + j.id + "/cancel")}>
                        取消
                      </Button>
                    ),
                },
              ]}
            />
          </section>
        )}
        {page === 2 && (
          <section>
            <h2>数据源凭据</h2>
            <p>仅显示名称。保存同名凭据会替换原值。</p>
            {data.credentials.map((n) => (
              <Tag key={n}>{n}</Tag>
            ))}
            <h2>最近操作</h2>
            {data.audit.map((a, i) => (
              <p key={i}>
                {new Date(a.at).toLocaleString()}　{a.action}
              </p>
            ))}
          </section>
        )}
      </article>
      <Modal
        open={!!modal}
        destroyOnHidden
        footer={null}
        title={modal === "pool" ? "新建清单" : "保存数据源凭据"}
        onCancel={() => open("")}
      >
        {modal && (
          <Form
            key={modal}
            layout="vertical"
            initialValues={modal === "pool" ? { mode: "light" } : {}}
            onFinish={(v) =>
              modal === "pool"
                ? send("pools", {
                    ...v,
                    symbols: v.symbols
                      .trim()
                      .toUpperCase()
                      .split(/[\s,，、]+/),
                  })
                : send("credentials", v)
            }
          >
            <Form.Item label="名称" name="name" rules={[{ required: true }]}>
              <Input
                maxLength={48}
                placeholder={
                  modal === "key"
                    ? "英文、数字、下划线或短横线"
                    : "例如 核心观察"
                }
              />
            </Form.Item>
            {modal === "pool" ? (
              <>
                <Form.Item label="采集模板" name="mode">
                  <Segmented
                    options={[
                      { label: "轻养 · 3 年", value: "light" },
                      { label: "精养 · 10 年", value: "deep" },
                    ]}
                  />
                </Form.Item>
                <Form.Item
                  label="证券代码（空格或逗号分隔）"
                  name="symbols"
                  rules={[{ required: true }]}
                >
                  <Input.TextArea
                    rows={4}
                    placeholder="SH.600519 SZ.000001 BJ.920001 HK.00700"
                  />
                </Form.Item>
              </>
            ) : (
              <Form.Item label="密钥" name="value" rules={[{ required: true }]}>
                <Input.Password autoComplete="off" />
              </Form.Item>
            )}
            <Button type="primary" htmlType="submit" loading={busy}>
              保存
            </Button>
          </Form>
        )}
      </Modal>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <ConfigProvider
    locale={zhCN}
    theme={{ token: { colorPrimary: "#087c72", borderRadius: 8 } }}
  >
    <QueryClientProvider client={client}>
      <App>
        <Workspace />
      </App>
    </QueryClientProvider>
  </ConfigProvider>,
);
