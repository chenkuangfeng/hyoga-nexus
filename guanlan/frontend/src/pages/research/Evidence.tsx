import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Card,
  Collapse,
  Empty,
  Form,
  Input,
  Select,
  Space,
} from "antd";
import { request, queryClient } from "../../api";
import { Snapshot, Dashboard, opts, dateText, layout } from "./model";

/** 按当前授权冻结并回看双时点证据。 */
export function Evidence({ data }: { data: Dashboard }) {
  const [ds, setDs] = useState("日线");
  const [symbol, setSymbol] = useState("");
  const [market, setMarket] = useState("SH");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [at, setAt] = useState("");
  const [mode, setMode] = useState("system");
  const q = useMutation({
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["collection", "research"] }),
    mutationFn: (id?: number) =>
      id
        ? request<Snapshot>("research/snapshots/" + id)
        : request<Snapshot>("research/snapshots", "POST", {
            dataset: ds,
            market,
            symbol: symbol.trim().toUpperCase() || null,
            start,
            end,
            mode,
            as_of: at ? at + ":00+08:00" : new Date().toISOString(),
          }),
  });
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Form layout="vertical">
        <div style={layout}>
          <Form.Item label="数据集">
            <Select
              options={opts([...data.public, ...data.datasets])}
              value={ds}
              onChange={setDs}
              showSearch
            />
          </Form.Item>
          <Form.Item label="市场">
            <Select
              options={opts(["SH", "SZ", "BJ", "HK"])}
              value={market}
              onChange={setMarket}
            />
          </Form.Item>
          <Form.Item label="证券代码（公共数据可留空）">
            <Input value={symbol} onChange={(e) => setSymbol(e.target.value)} />
          </Form.Item>
          <Form.Item label="起日">
            <Input
              type="date"
              value={start}
              onChange={(e) => setStart(e.target.value)}
            />
          </Form.Item>
          <Form.Item label="止日">
            <Input
              type="date"
              value={end}
              onChange={(e) => setEnd(e.target.value)}
            />
          </Form.Item>
          <Form.Item label="截止时间（北京时间，默认现在）">
            <Input
              type="datetime-local"
              value={at}
              onChange={(e) => setAt(e.target.value)}
            />
          </Form.Item>
          <Form.Item label="可见性">
            <Select
              options={[
                { value: "system", label: "系统已观测" },
                { value: "public", label: "市场已公开" },
              ]}
              value={mode}
              onChange={setMode}
            />
          </Form.Item>
        </div>
        <Space wrap>
          <Button
            type="primary"
            disabled={!start || !end}
            loading={q.isPending}
            onClick={() => q.mutate(undefined)}
          >
            冻结证据
          </Button>
          <Select
            aria-label="读取快照"
            placeholder="最近快照"
            style={{ minWidth: 240 }}
            value={null}
            options={data.snapshots.map((v) => ({
              value: v.id,
              label:
                "#" +
                v.id +
                " " +
                v.query.dataset +
                " " +
                dateText(v.query.as_of),
            }))}
            onChange={(id) => q.mutate(Number(id))}
          />
        </Space>
      </Form>
      {q.isError && <Alert type="error" message={q.error.message} />}
      {q.data && !q.isError && (
        <Card
          title={
            "快照 #" +
            q.data.id +
            " · " +
            q.data.query.dataset +
            " · 匹配 " +
            q.data.query.matched +
            " 条，展示 " +
            q.data.rows.length +
            " 条"
          }
        >
          {!q.data.rows.length ? (
            <Empty description="该时点没有可见记录" />
          ) : (
            <Collapse
              items={q.data.rows.map((r) => ({
                key: r.evidence_id,
                label:
                  "#" +
                  r.evidence_id +
                  " · " +
                  r.day +
                  " " +
                  r.symbol +
                  " · " +
                  r.provider +
                  (r.is_degraded ? " · 降级" : "") +
                  " · 缺 " +
                  r.missing.length +
                  " 项",
                children: (
                  <pre
                    style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}
                  >
                    {JSON.stringify(r, null, 2)}
                  </pre>
                ),
              }))}
            />
          )}
        </Card>
      )}
    </Space>
  );
}
