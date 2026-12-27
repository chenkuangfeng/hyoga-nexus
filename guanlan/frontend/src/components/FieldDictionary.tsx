import { datasetLabel } from "../collection";
import { useState } from "react";
import { Button, Drawer, Input, Select, Space, Table, Typography } from "antd";
import csv from "../../../docs/design/collection-fields.csv?raw";

// 该字典每条定义占一行，复合业务键在 CSV 中用双引号包裹。
const [headers, ...fields] = csv
  .trim()
  .split(/\r?\n/)
  .map((line) =>
    Array.from(line.matchAll(/(?:^|,)(?:"((?:[^"]|"")*)"|([^,]*))/g), (match) =>
      (match[1] ?? match[2]).replaceAll('""', '"'),
    ),
  );
for (const row of fields) row[1] = datasetLabel(row[1]);
const sets = [...new Set(fields.map((row) => row[1]))].sort((a, b) =>
  a.localeCompare(b, "zh"),
);

/** 离线查阅设计字段，列出的来源和市场不代表运行状态或实际授权。 */
export function FieldDictionary() {
  const [open, setOpen] = useState(false);
  const [dataset, setDataset] = useState<string>();
  const [search, setSearch] = useState("");
  const query = search.trim().toLowerCase();
  const rows = fields.filter(
    (row) =>
      (!dataset || row[1] === dataset) &&
      row.some((value) => value.toLowerCase().includes(query)),
  );
  return (
    <>
      <Button onClick={() => setOpen(true)}>字段字典</Button>
      <Drawer
        title="采集字段字典"
        width="min(1100px, 100vw)"
        open={open}
        onClose={() => setOpen(false)}
      >
        <Typography.Paragraph type="secondary">
          共 {sets.length} 组、{fields.length}{" "}
          条定义，含规划字段。支持按组读取本地文件，联网能力以计划任务的可选数据集为准。
        </Typography.Paragraph>
        <Space wrap style={{ marginBottom: 16 }}>
          <Select
            aria-label="选择数据集"
            showSearch
            allowClear
            placeholder="全部数据集"
            style={{ width: 180 }}
            value={dataset}
            onChange={setDataset}
            options={sets.map((value) => ({ value, label: value }))}
          />
          <Input
            allowClear
            aria-label="检索字段"
            placeholder="字段、来源或单位"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <Typography.Text>匹配 {rows.length} 条</Typography.Text>
        </Space>
        <Table<string[]>
          rowKey={(row) => row[1] + "/" + row[7]}
          dataSource={rows}
          size="small"
          scroll={{ x: 1450 }}
          pagination={{ pageSize: 20, showSizeChanger: false }}
          columns={[1, 8, 7, 9, 10, 2, 4, 5, 6, 0, 3].map((index) => ({
            title: headers[index],
            dataIndex: index,
            key: index,
            fixed: index === 1 ? "left" : undefined,
            width: index === 6 ? 230 : index === 7 ? 185 : 115,
          }))}
        />
      </Drawer>
    </>
  );
}
