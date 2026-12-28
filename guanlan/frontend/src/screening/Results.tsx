import { BasketTools } from "./BasketTools";
import { App, Button, Pagination, Select, Space, Table, Tabs } from "antd";
import { useState } from "react";
import { queryClient, request } from "../api";
import {
  exportRows,
  markets,
  states,
  type Catalog,
  type Screen,
  type Result,
  type ResultRow,
} from "./model";

/** 只导出当前状态的全部行。切换状态时清空勾选，避免跨页误操作。 */
export function Results({
  data,
  spec,
  catalog,
  open,
  refresh,
}: {
  data: Result;
  spec: Screen;
  catalog: Catalog;
  open: (row: ResultRow) => void;
  refresh: () => void;
}) {
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [status, setStatus] = useState<ResultRow["status"]>("hit");
  const [selected, select] = useState<string[]>([]);
  const [group, setGroup] = useState<number>();
  const [busy, setBusy] = useState(false);
  const { message } = App.useApp();
  const fields = data.fields.map((k) =>
    catalog.metrics.find((m) => m.key === k)!,
  );
  const rows = data.rows.filter((r) => r.status === status);
  async function append() {
    setBusy(true);
    try {
      const res = await request<{ added: number }>(
        "screening/members",
        "POST",
        { group_id: group, symbols: selected },
      );
      if (res) {
        message.success("已新增 " + res.added + " 只，已在组内的股票自动跳过");
        select([]);
        refresh();
        void queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      }
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div className="sc-flex sc-tools">
        <small>
          {Object.entries(data.dates)
            .map(([m, d]) => markets[m] + " " + (d ?? "暂无日线"))
            .join("　")}
        </small>
        <Tabs
          activeKey={status}
          onChange={(v) => {
            setPage(1);
            setStatus(v as ResultRow["status"]);
            select([]);
          }}
          items={Object.entries(states).map(([key, label]) => ({
            key,
            label:
              label +
              " (" +
              data.rows.filter((r) => r.status === key).length +
              ")",
          }))}
        />
        <Space wrap size={6}>
          <BasketTools symbols={selected} data={data} spec={spec} />
          <Select
            aria-label="目标分组"
            placeholder="选择目标分组"
            style={{ width: 132 }}
            value={group}
            options={catalog.groups.map((g) => ({
              label: g.name,
              value: g.id,
            }))}
            onChange={setGroup}
            notFoundContent="请先在我的自选创建分组"
          />
          <Button
            disabled={!selected.length || !group}
            loading={busy}
            onClick={append}
          >
            加入自选及分组 ({selected.length})
          </Button>
          <Button
            disabled={!rows.length}
            onClick={() => exportRows(rows, fields, status)}
          >
            导出 CSV
          </Button>
        </Space>
      </div>
      <div className="sc-grid">
        <Table<ResultRow>
          rowKey="symbol"
          size="small"
          dataSource={rows}
          scroll={{ x: "max-content", y: "100%" }}
          pagination={{ current: page, pageSize, position: ["none", "none"] }}
          locale={{
            emptyText: data.rows.length
              ? "暂无" + states[status] + "的股票"
              : "没有匹配的证券，请检查本地名录和选股范围",
          }}
          rowSelection={{
            selectedRowKeys: selected,
            onChange: (keys) => select(keys.map(String)),
          }}
          columns={[
            {
              title: "股票",
              fixed: "left",
              width: 164,
              sorter: (a, b) => a.symbol.localeCompare(b.symbol),
              render: (_, r) => (
                <Button size="small" type="link" onClick={() => open(r)}>
                  {r.name} {r.symbol}
                </Button>
              ),
            },
            {
              title: "基准日",
              dataIndex: "day",
              render: (d) => d ?? "—",
              sorter: (a, b) => (a.day ?? "").localeCompare(b.day ?? ""),
            },
            ...fields.map(({ key, label, unit, daily }) => ({
              key,
              title: label + (unit ? " (" + unit + ")" : ""),
              align: "right" as const,
              sorter: (a: ResultRow, b: ResultRow) =>
                (a.values[key] ?? -Infinity) - (b.values[key] ?? -Infinity),
              render: (_: unknown, r: ResultRow) => (
                <>
                  {r.values[key]?.toLocaleString("zh-CN", {
                    maximumFractionDigits: 6,
                  }) ?? "—"}
                  {r.estimated?.includes(key) && (
                    <small title="以当日不复权收盘价和当时已生效的股本推算">
                      （推算）
                    </small>
                  )}
                  {!daily && (
                    <small style={{ display: "block" }}>{r.dates[key]}</small>
                  )}
                </>
              ),
            })),
            {
              title: "缺失说明",
              render: (_, r) => (
                <div style={{ maxWidth: 300 }}>
                  {r.missing.join("；") || "—"}
                </div>
              ),
            },
          ]}
        />
      </div>
      <Pagination
        size="small"
        hideOnSinglePage
        showSizeChanger
        current={page}
        pageSize={pageSize}
        total={rows.length}
        onChange={(p, size) => {
          setPage(p);
          setPageSize(size);
        }}
      />
    </>
  );
}
