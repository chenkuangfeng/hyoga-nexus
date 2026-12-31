import { useState } from "react";
import { Button, Checkbox, Flex, Input, Select, Table, Typography } from "antd";

type Entry = { id: string; group: string; formula: string };
const storage = "guanlan:factor-favorites";
/** 因子目录只保存本机收藏编号。选择事件特征时不将非事件股票补零。 */
export function FactorDirectory({
  items,
  study,
}: {
  items: Entry[];
  study: (key: string) => void;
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
    [only, setOnly] = useState(false);
  const visible = items.filter(
    (r) =>
      (!group || r.group === group) &&
      (!only || favorites.includes(r.id)) &&
      [r.id, r.group, r.formula].join(" ").toLowerCase().includes(search),
  );
  return (
    <Flex vertical gap={12}>
      <Flex wrap gap={12} align="center">
        <Input.Search
          style={{ maxWidth: 320 }}
          placeholder="搜索编号、来源或公式"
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
        <Checkbox checked={only} onChange={(e) => setOnly(e.target.checked)}>
          只看收藏
        </Checkbox>
        <Typography.Text type="secondary">{visible.length} 项</Typography.Text>
      </Flex>
      <Table<Entry>
        size="small"
        rowKey="id"
        dataSource={visible}
        scroll={{ x: 800 }}
        columns={[
          { title: "因子", dataIndex: "id", width: 172 },
          { title: "来源", dataIndex: "group", width: 196 },
          { title: "公式与指标", dataIndex: "formula" },
          {
            title: "操作",
            width: 180,
            render: (_, r) => (
              <Flex align="center">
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
                {r.id.startsWith("dragon.") ? (
                  <a
                    href="#/hot-money/lab"
                    onClick={() =>
                      sessionStorage.setItem("gl.factor", r.id.slice(7))
                    }
                  >
                    龙虎榜实验
                  </a>
                ) : (
                  <Button type="link" onClick={() => study(r.id)}>
                    研究
                  </Button>
                )}
              </Flex>
            ),
          },
        ]}
      />
    </Flex>
  );
}
