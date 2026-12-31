import { ModuleTabs } from "./ModuleTabs";
import { useState } from "react";
import {
  App,
  Button,
  Checkbox,
  Flex,
  Input,
  Modal,
  Pagination,
  Select,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import { useQueryClient } from "@tanstack/react-query";
import { request } from "../../api";
import { FeatureMatrix } from "./FeatureMatrix";
import { CustomFeature } from "./CustomFeature";
import {
  describeFeature,
  mergeKeys,
  shortName,
  templates,
  type Directory,
} from "./featureCatalog";
import "./features.css";
type Suggested = { field: string; weight: number }[];
type Props = {
  value?: string[];
  onChange?: (keys: string[], suggested?: Suggested) => void;
  limit?: number;
  compact?: boolean;
  id?: string;
};
/** 独立编辑草稿。仅确认后写回表单，目录收藏和命名模板独立持久化。 */
export function FeaturePicker({
  value = [],
  onChange,
  limit = 360,
  compact,
  id,
}: Props) {
  const client = useQueryClient();
  const data = client.getQueryData<Directory>(["quant"])!;
  const [draft, setDraft] = useState<string[] | null>(null);
  const features = Object.entries(data.factors)
    .filter(([k]) => !k.startsWith("dragon."))
    .map(([k, v]) => describeFeature(k, v));
  const groups = new Map<string, number>();
  for (const x of features)
    if (value.includes(x.id))
      groups.set(x.category, (groups.get(x.category) ?? 0) + 1);
  return (
    <>
      <Flex align="center" wrap gap={8}>
        <Button
          id={id}
          aria-label={compact ? "批量选特征" : "选择特征"}
          onClick={() => setDraft([...value])}
        >
          {compact ? "批量选特征" : "选择特征"} · {value.length}/{limit}
        </Button>
        {!compact &&
          [...groups].map(([k, n]) => (
            <Tag key={k}>
              {k} {n}
            </Tag>
          ))}
      </Flex>
      {draft && (
        <Chooser
          {...{ features, data, draft, limit }}
          update={setDraft}
          close={() => setDraft(null)}
          confirm={(suggested) => {
            onChange?.(draft, suggested);
            setDraft(null);
          }}
        />
      )}
    </>
  );
}
function Chooser({
  features,
  data,
  draft,
  limit,
  update,
  close,
  confirm,
}: {
  features: ReturnType<typeof describeFeature>[];
  data: Directory;
  draft: string[];
  limit: number;
  update: (v: string[]) => void;
  close: () => void;
  confirm: (suggested: Suggested) => void;
}) {
  const [suggested, suggest] = useState<Suggested>([]);
  const [category, setCategory] = useState("全部"),
    [search, setSearch] = useState(""),
    [mode, setMode] = useState("列表"),
    [preset, setPreset] = useState("基础 20 项"),
    [name, setName] = useState(""),
    [saving, setSaving] = useState(false);
  const storage = "guanlan:factor-favorites";
  const [stars, setStars] = useState<string[]>(() => {
    try {
      const a = JSON.parse(localStorage.getItem(storage) ?? "[]");
      return Array.isArray(a) ? a : [];
    } catch {
      return [];
    }
  });
  const { message } = App.useApp(),
    client = useQueryClient();
  const chosen = new Set(draft);
  const items = features.filter((x) =>
    [x.id, x.description, x.formula, x.group, x.category]
      .join(" ")
      .toLowerCase()
      .includes(search.trim().toLowerCase()),
  );
  const match = (c: string, id: string, g: string) =>
    c === "全部" || (c === "收藏" ? stars.includes(id) : c === g);
  const visible = items.filter((x) => match(category, x.id, x.category));
  const byId = new Map(features.map((x) => [x.id, x]));
  const presets = templates(data, features);
  const selected = presets.find((p) => p.label === preset) ?? presets[0];
  const unique: string[] = [];
  const seen = new Set<string>();
  for (const k of draft) {
    const identity = data.factors[k]?.alias ?? k;
    if (seen.has(identity)) continue;
    seen.add(identity);
    unique.push(k);
  }
  const clean = unique.filter(
    (k) => !["常量", "近似常量"].includes(data.factors[k]?.warning ?? ""),
  );
  const missing = draft.filter((k) => !byId.has(k));
  const groups = ["全部", "收藏", ...new Set(features.map((x) => x.category))];
  const matrix = visible.filter((x) => x.period !== undefined);
  const scope = mode === "周期矩阵" ? matrix : visible;
  const [page, setPage] = useState(1);
  const current = Math.min(page, Math.max(1, Math.ceil(visible.length / 30)));
  function change(keys: string[], action: string, template = false) {
    const next = mergeKeys(draft, keys, action);
    if (next.length > limit && next.length >= draft.length) {
      message.warning(
        "操作后共 " +
          next.length +
          " 项，当前最多 " +
          limit +
          " 项，请缩小范围",
      );
      return;
    }
    const source =
      template &&
      data.recipes?.find(
        (r) => r.kind === "因子组合" && r.body.features === keys,
      );
    const applied =
      source && action !== "排除"
        ? keys
            .filter((k) => action === "替换" || !draft.includes(k))
            .map(
              (field) =>
                source.body.weights?.find((w) => w.field === field) ?? {
                  field,
                  weight: 1,
                },
            )
        : [];
    suggest([
      ...applied,
      ...suggested.filter(
        (w) =>
          next.includes(w.field) && !applied.some((a) => a.field === w.field),
      ),
    ]);
    update(next);
  }
  async function save() {
    setSaving(true);
    try {
      const res = await request<{ id: number }>("quant/recipes", "POST", {
        name: name.trim(),
        kind: "因子组合",
        features: draft,
      });
      message.success("已保存组合 #" + res?.id);
      setName("");
      await client.invalidateQueries({ queryKey: ["quant"], exact: true });
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }
  return (
    <Modal
      title="选择特征"
      open
      onCancel={close}
      onOk={() => confirm(suggested)}
      width={1190}
      centered
      okText="确认选择"
      cancelText="取消"
      okButtonProps={{ disabled: !!missing.length || draft.length > limit }}
      styles={{ body: { maxHeight: "74vh", overflow: "auto" } }}
    >
      <Flex gap={8} wrap align="center">
        <Select
          aria-label="特征模板"
          style={{ width: 222 }}
          showSearch
          optionFilterProp="label"
          value={selected.label}
          options={presets.map((p) => ({
            value: p.label,
            label: p.label + " · " + p.keys.length + " 项",
          }))}
          onChange={setPreset}
        />
        {["替换", "追加", "排除"].map((m) => (
          <Button key={m} onClick={() => change(selected.keys, m, true)}>
            {m}
          </Button>
        ))}
        <Typography.Text type="secondary">
          可新增 {selected.keys.filter((k) => !chosen.has(k)).length} 项
        </Typography.Text>
        <Input
          allowClear
          placeholder="搜索中文说明、编号、来源或公式"
          style={{ flex: "1 1 230px" }}
          onChange={(e) => {
            setPage(1);
            setSearch(e.target.value);
          }}
        />
      </Flex>
      <div className="ft-grid">
        <nav aria-label="特征分类">
          {groups.map((c) => (
            <button
              key={c}
              aria-pressed={c === category}
              onClick={() => {
                setPage(1);
                setCategory(c);
                if (mode === "自定义公式") setMode("列表");
              }}
            >
              {c}
              <small>
                {items.filter((x) => match(c, x.id, x.category)).length}
              </small>
            </button>
          ))}
        </nav>
        <section>
          <ModuleTabs
            className="ft-tabs"
            labels={{
              列表: "列表",
              周期矩阵: "周期矩阵",
              自定义公式: "自定义公式",
            }}
            active={mode}
            onChange={setMode}
          >
            {mode === "自定义公式" ? (
              <CustomFeature
                add={(k) => {
                  change([k], "追加");
                  setCategory("自定义");
                  setSearch("");
                  setPage(1);
                  setMode("列表");
                }}
              />
            ) : (
              <>
                <Flex gap={6} wrap align="center">
                  <small>{scope.length} 项</small>
                  {["全选", "反选", "移除"].map((m, i) => (
                    <Button
                      type="link"
                      size="small"
                      key={m}
                      onClick={() =>
                        change(
                          scope.map((x) => x.id),
                          ["追加", "反选", "排除"][i],
                        )
                      }
                    >
                      {m}
                    </Button>
                  ))}
                </Flex>
                {mode === "列表" && visible.length > 30 && (
                  <Pagination
                    size="small"
                    showSizeChanger={false}
                    total={visible.length}
                    current={current}
                    pageSize={30}
                    onChange={setPage}
                  />
                )}
                <div className="ft-scroll">
                  {!scope.length ? (
                    <Typography.Text type="secondary">
                      {mode === "周期矩阵"
                        ? "当前分类没有可展开的周期，请切换到列表或其他分类。"
                        : "没有匹配的特征"}
                    </Typography.Text>
                  ) : mode === "周期矩阵" ? (
                    [false, true].map((lag) => {
                      const rows = matrix.filter(
                        (x) => (x.category === "历史量价") === lag,
                      );
                      return rows.length ? (
                        <FeatureMatrix
                          key={String(lag)}
                          items={rows}
                          chosen={chosen}
                          change={change}
                        />
                      ) : null;
                    })
                  ) : (
                    visible.slice((current - 1) * 30, current * 30).map((x) => (
                      <div className="ft-line" key={x.id}>
                        <Checkbox
                          checked={chosen.has(x.id)}
                          onChange={(e) =>
                            change([x.id], e.target.checked ? "追加" : "排除")
                          }
                        >
                          <strong>{shortName(x.id)}</strong> · {x.description}
                          <small>
                            {x.group} ·{" "}
                            {x.alias
                              ? "同义 " + x.alias + " · "
                              : x.warning
                                ? x.warning + " · "
                                : ""}
                            {x.formula}
                          </small>
                        </Checkbox>
                        <Button
                          type="text"
                          aria-label={"收藏 " + x.id}
                          aria-pressed={stars.includes(x.id)}
                          onClick={() => {
                            const a = mergeKeys(stars, [x.id], "反选");
                            setStars(a);
                            localStorage.setItem(storage, JSON.stringify(a));
                          }}
                        >
                          {stars.includes(x.id) ? "★" : "☆"}
                        </Button>
                      </div>
                    ))
                  )}
                </div>
              </>
            )}
          </ModuleTabs>
        </section>
        <section>
          <Flex align="center" justify="space-between">
            <strong>
              已选 {draft.length} / {limit}
            </strong>
            <Button
              size="small"
              type="link"
              onClick={() => {
                suggest([]);
                update([]);
              }}
            >
              清空
            </Button>
          </Flex>
          {clean.length !== draft.length && (
            <Button size="small" onClick={() => update(clean)}>
              去重及去常量 · 可减 {draft.length - clean.length} 项
            </Button>
          )}
          {missing.length > 0 && (
            <Typography.Text type="danger">
              {missing.length} 个不可用，请移除
            </Typography.Text>
          )}
          <div className="ft-scroll">
            {draft.map((k, i) => (
              <div key={k} className="ft-line">
                <Tooltip title={byId.get(k)?.description ?? "不可用"}>
                  <span>
                    {i + 1} · {shortName(k)}
                  </span>
                </Tooltip>
                <Button
                  size="small"
                  type="text"
                  aria-label={"移除 " + k}
                  onClick={() => change([k], "排除")}
                >
                  ×
                </Button>
              </div>
            ))}
          </div>
          <Input
            placeholder="新组合名称"
            maxLength={48}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <Button
            disabled={!name.trim() || !draft.length || !!missing.length}
            loading={saving}
            onClick={save}
          >
            另存为因子组合
          </Button>
        </section>
      </div>
    </Modal>
  );
}
