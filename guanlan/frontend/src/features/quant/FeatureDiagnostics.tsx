import { target } from "./targets";
import { useState } from "react";
import {
  Alert,
  App,
  Button,
  Flex,
  Form,
  Modal,
  Popconfirm,
  Select,
  Table,
  Tag,
  Typography,
} from "antd";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { request } from "../../api";
import { shortName } from "./featureCatalog";
type Row = {
  key: string;
  flags: string[];
  quantiles?: number[];
  processed: number;
  filled: number;
  first_gap: string | null;
  coverage: number;
  maximum?: number;
  peer?: string;
  preview: (number | null)[];
};
export type Diagnosis = {
  window: string;
  preview_summary?: {
    stocks: number;
    days: number;
    joint: number;
    labels: number;
    coverage: number;
    flagged: number;
    distribution: number[];
    positive: number | null;
    horizon: number;
    target: string;
  };
  start: string;
  end: string;
  observations: number;
  sample: number;
  memory: number;
  rows: Row[];
  labels: string[];
  matrix: (number | null)[][];
};
/** 只允许从当前表单提交的同一份配置中删除列，历史报告只读。 */
export function FeatureDiagnostics() {
  const form = Form.useFormInstance(),
    client = useQueryClient(),
    { message } = App.useApp();
  const [task, setTask] = useState<{ id: number; snapshot: string }>(),
    [open, setOpen] = useState(false),
    [busy, setBusy] = useState(false);
  const query = useQuery({
    queryKey: ["feature-diagnostic", task?.id],
    enabled: !!task && open,
    queryFn: () =>
      request<{ state: string; error: string; result?: Diagnosis }>(
        "quant/runs/" + task!.id,
      ),
    refetchInterval: (q) =>
      ["done", "error", "cancelled"].includes(q.state.data?.state ?? "")
        ? false
        : 1800,
  });
  async function run() {
    setBusy(true);
    try {
      const { learning, rules, days, end, pool } = await form.validateFields(
        [["learning"], ["rules"], ["days"], ["end"], ["pool"]],
        { recursive: true },
      );
      const snapshot = JSON.stringify(form.getFieldsValue());
      const job = await request<{ id: number }>("quant/runs", "POST", {
        kind: "diagnostic",
        pool,
        learning,
        rules,
        days,
        end: end || null,
      });
      if (job) {
        setTask({ id: job.id, snapshot });
        setOpen(true);
        client.invalidateQueries({ queryKey: ["quant"], exact: true });
      }
    } catch (e) {
      message.error(e instanceof Error ? e.message : "请先检查样本与分段配置");
    } finally {
      setBusy(false);
    }
  }
  const state = query.data?.state;
  return (
    <Flex wrap gap={10}>
      <Button loading={busy} onClick={run}>
        特征诊断
      </Button>
      {task && (
        <Button type="link" onClick={() => setOpen(true)}>
          查看诊断 #{task.id}
        </Button>
      )}
      <Modal
        open={open}
        title={"训练段特征诊断 #" + task?.id}
        width={1080}
        onCancel={() => setOpen(false)}
        footer={null}
      >
        {query.data?.result ? (
          <DiagnosticReport
            key={task?.id}
            data={query.data.result}
            remove={(keys) => {
              if (JSON.stringify(form.getFieldsValue()) !== task?.snapshot) {
                message.warning("当前配置已经变化，请重新诊断");
                return;
              }
              form.setFieldValue(
                ["learning", "features"],
                query
                  .data!.result!.rows.filter((x) => !keys.includes(x.key))
                  .map((x) => x.key),
              );
              setOpen(false);
            }}
          />
        ) : (
          <Alert
            message={
              query.error?.message ||
              query.data?.error ||
              (state === "cancelled"
                ? "任务已取消"
                : "正在排队或计算，请确认 Worker 已启动。关闭后可再查看。")
            }
          />
        )}
      </Modal>
    </Flex>
  );
}
/** 原始列先做质量检查，再由用户决定移除哪些特征。热力图只绘制当前窗口。 */
export function DiagnosticReport({
  data,
  remove,
}: {
  data: Diagnosis;
  remove?: (keys: string[]) => void;
}) {
  const [keys, set] = useState<string[]>([]),
    [offset, move] = useState(0),
    [colOffset, moveCol] = useState(0);
  const ranges = data.rows.flatMap((_, i) =>
    i % 16
      ? []
      : [{ value: i, label: i + 1 + "–" + Math.min(i + 16, data.rows.length) }],
  );
  const stats = data.preview_summary;
  const columns = data.rows.slice(colOffset, colOffset + 16);
  const block = data.rows.slice(offset, offset + 16);
  return (
    <Flex vertical gap={10}>
      <Typography.Text>
        {data.window} · {data.start} 至 {data.end} · 原始观测{" "}
        {data.observations} · 相关性样本 {data.sample} · 完整特征矩阵约{" "}
        {(data.memory / 1048576).toFixed(1)} MiB
      </Typography.Text>
      {stats && (
        <Alert
          type={stats.flagged ? "warning" : "info"}
          message={
            stats.stocks +
            " 只证券 · " +
            stats.days +
            " 日 · 特征平均覆盖率 " +
            (stats.coverage * 100).toFixed(1) +
            "% · " +
            stats.flagged +
            " 项质量提示"
          }
          description={
            target(stats) +
            " · 训练段 " +
            stats.joint +
            " 条特征与标签均可用 · 有效标签 " +
            stats.labels +
            " 条 · T+" +
            stats.horizon +
            " · 标签分位数（5% / 50% / 95%） " +
            (stats.distribution.map((n) => n.toFixed(4)).join(" / ") || "—") +
            " · 正值比例 " +
            (stats.positive == null
              ? "—"
              : (stats.positive * 100).toFixed(1) + "%")
          }
        />
      )}
      {remove && (
        <Flex gap={8}>
          <Button
            onClick={() =>
              set(data.rows.filter((r) => r.flags.length).map((r) => r.key))
            }
          >
            选择异常列
          </Button>
          <Popconfirm
            title="从当前配置移除所选特征？"
            onConfirm={() => remove(keys)}
          >
            <Button
              danger
              disabled={!keys.length || keys.length === data.rows.length}
            >
              移除已选 {keys.length} 项
            </Button>
          </Popconfirm>
        </Flex>
      )}
      <Table<Row>
        size="small"
        dataSource={data.rows}
        scroll={{ x: 900 }}
        rowSelection={
          remove
            ? { selectedRowKeys: keys, onChange: (k) => set(k.map(String)) }
            : undefined
        }
        columns={[
          { title: "特征", render: (_, r) => shortName(r.key) },
          {
            title: "原始覆盖率",
            render: (_, r) => (100 * r.coverage).toFixed(1) + "%",
          },
          {
            title: "处理后覆盖率",
            render: (_, r) => (100 * r.processed).toFixed(1) + "%",
          },
          { title: "填充数", dataIndex: "filled" },
          { title: "处理后首处缺失", render: (_, r) => r.first_gap ?? "—" },
          {
            title: "原始缺失率",
            render: (_, r) => (100 - 100 * r.coverage).toFixed(1) + "%",
          },
          {
            title: "最大绝对相关",
            render: (_, r) =>
              r.peer ? shortName(r.peer) + " · " + r.maximum : "—",
          },
          {
            title: "状态",
            render: (_, r) =>
              r.flags.length
                ? r.flags.map((f) => (
                    <Tag key={f} color="orange">
                      {f}
                    </Tag>
                  ))
                : "正常",
          },
          ...(stats
            ? [
                {
                  title: "特征分位数 P5 / P50 / P95",
                  render: (_: unknown, r: Row) =>
                    r.quantiles?.map((n) => n.toPrecision(3)).join(" / ") ||
                    "—",
                },
              ]
            : []),
          ...data.labels.map((title, i) => ({
            title,
            render: (_: unknown, r: Row) => r.preview[i]?.toPrecision(5) ?? "—",
          })),
        ]}
      />
      <details>
        <summary>相关性热力图 · 正相关为蓝，负相关为红</summary>
        <Flex gap={8}>
          行{" "}
          <Select
            aria-label="热力图行"
            value={offset}
            onChange={move}
            options={ranges}
            style={{ width: 120 }}
          />
          列{" "}
          <Select
            aria-label="热力图列"
            value={colOffset}
            onChange={moveCol}
            options={ranges}
            style={{ width: 120 }}
          />
        </Flex>
        <div style={{ overflow: "auto" }}>
          <table className="ft-matrix">
            <thead>
              <tr>
                <th>相关系数</th>
                {columns.map((r) => (
                  <th key={r.key}>{shortName(r.key)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.map((r, i) => (
                <tr key={r.key}>
                  <th>{shortName(r.key)}</th>
                  {columns.map((c, j) => {
                    const v = data.matrix[offset + i][colOffset + j];
                    return (
                      <td
                        key={c.key}
                        style={{
                          background: v
                            ? "rgba(" +
                              (v > 0 ? "22,119,255" : "220,48,68") +
                              "," +
                              Math.abs(v) * 0.48 +
                              ")"
                            : undefined,
                        }}
                      >
                        {v?.toFixed(2) ?? "—"}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </Flex>
  );
}
