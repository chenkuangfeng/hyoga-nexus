import { shortName } from "./featureCatalog";
import { useState } from "react";
import { Button, Checkbox, Flex, Input, Select, Table, Typography } from "antd";

import type { FactorInfo } from "./FactorLabels";
type Entry = FactorInfo & { id: string };
const storage = "guanlan:factor-favorites";
/** 因子目录只保存本机收藏编号。选择事件特征时不将非事件股票补零。 */
export function FactorDirectory({
  items,
  edit,
}: {
  edit: (r: Entry) => void;
  items: Entry[];
}) {
  const [favorites, setFavorites] = useState<string[]>(() => {
    try {
      const value = JSON.parse(localStorage.getItem(storage) ?? "[]");
      return Array.isArray(value) ? value : [];
    } catch {
      return [];
    }
  });
  const [group, setGroup] = useState<string>(),
    [search, setSearch] = useState(""),
    [only, setOnly] = useState(false),
    [flag, setFlag] = useState<string>();
  const visible = items.filter(
    (r) =>
      (!group || r.group === group) &&
      (!flag || (flag === "别名" ? r.alias : r.warning)) &&
      (!only || favorites.includes(r.id)) &&
      [r.id, r.group, r.formula, r.description, r.alias, r.warning]
        .join(" ")
        .toLowerCase()
        .includes(search),
  );
  return (
    <Flex vertical gap={12}>
      <Flex wrap gap={12} align="center">
        <Input.Search
          style={{ maxWidth: 320 }}
          placeholder="搜索中文说明、编号、来源或公式"
          allowClear
          onChange={(e) => setSearch(e.target.value.toLowerCase())}
        />
        <Select
          showSearch
          allowClear
          style={{ width: 245 }}
          placeholder="全部因子类别"
          value={group}
          onChange={setGroup}
          options={[...new Set(items.map((x) => x.group))].map((value) => ({
            value,
          }))}
        />
        <Select
          allowClear
          style={{ width: 165 }}
          placeholder="全部质量标记"
          aria-label="质量标记"
          value={flag}
          onChange={setFlag}
          options={[
            { value: "别名", label: "重复别名" },
            { value: "注意", label: "质量提示" },
          ]}
        />
        <Checkbox checked={only} onChange={(e) => setOnly(e.target.checked)}>
          只看收藏
        </Checkbox>
        <Typography.Text type="secondary">{visible.length} 项</Typography.Text>
      </Flex>
      <Table<Entry>
        size="small"
        rowKey="id"
        dataSource={visible}
        scroll={{ x: 1100 }}
        columns={[
          { title: "因子", dataIndex: "id", render: shortName, width: 172 },
          { title: "来源", dataIndex: "group", width: 196 },
          {
            title: "质量与依赖",
            width: 190,
            render: (_, r) => (
              <span>
                {r.alias
                  ? "同义 " + r.alias
                  : (r.warning ?? r.requires?.join("、") ?? "—")}
              </span>
            ),
          },
          { title: "中文说明", dataIndex: "description", width: 365 },
          {
            title: "公式与指标",
            dataIndex: "formula",
            render: (t: string) => (
              <span style={{ overflowWrap: "anywhere" }}>{t}</span>
            ),
          },
          {
            title: "操作",
            width: 144,
            render: (_, r) => (
              <Flex align="center">
                {r.id.startsWith("X.") && (
                  <Button type="link" size="small" onClick={() => edit(r)}>
                    编辑
                  </Button>
                )}
                <Button
                  size="small"
                  type="text"
                  onClick={() => {
                    const next = favorites.includes(r.id)
                      ? favorites.filter((x) => x !== r.id)
                      : [...favorites, r.id];
                    setFavorites(next);
                    localStorage.setItem(storage, JSON.stringify(next));
                  }}
                >
                  {favorites.includes(r.id) ? "取消收藏" : "收藏"}
                </Button>
              </Flex>
            ),
          },
        ]}
      />
    </Flex>
  );
}
