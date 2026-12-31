import {
  Button,
  Checkbox,
  Empty,
  Flex,
  Input,
  Modal,
  Tag,
  Typography,
} from "antd";
import { useState } from "react";

interface Props {
  dataset: string;
  ths?: boolean;
  label: string;
  directory?: string[];
  examples?: string[];
  selected: string[];
  disabled: boolean;
  all: boolean;
  canUseDirectory: boolean;
  onAll: (all: boolean) => void;
  onChange: (names: string[]) => void;
}

/** 每个数据集独立选择是否遍历目录。弹窗草稿只在确定时写回计划。 */
export function BoardTargets(p: Props) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState<string[]>([]);
  const names = p.directory?.length ? p.directory : (p.examples ?? []);
  const key = query.trim();
  const options = [...new Set([...names, ...draft])].filter((n) =>
    n.toLowerCase().includes(key.toLowerCase()),
  );
  const valid = /^[一-鿿a-zA-Z0-9Ⅰ-Ⅻ +&()（）._/-]{1,32}$/.test(key);
  function toggle(name: string) {
    setDraft((old) =>
      old.includes(name)
        ? old.filter((n) => n !== name)
        : old.length < 20
          ? [...old, name]
          : old,
    );
  }
  return (
    <Flex vertical gap={6} style={{ minWidth: 0 }}>
      {p.ths ? (
        <Typography.Text type="secondary">同花顺 · 按名称采集</Typography.Text>
      ) : (
        <Checkbox
          aria-label={p.dataset + "全部目录成员"}
          checked={p.all}
          disabled={p.disabled || !p.canUseDirectory}
          onChange={(e) => p.onAll(e.target.checked)}
        >
          全部{p.label}
        </Checkbox>
      )}
      {p.all ? (
        <Typography.Text type="secondary">
          东方财富目录 ·{" "}
          {p.directory?.length ? p.directory.length + " 项" : "待采集目录"}
        </Typography.Text>
      ) : (
        <Button
          disabled={p.disabled}
          danger={!p.selected.length && !p.disabled}
          onClick={() => {
            setDraft(p.selected);
            setQuery("");
            setOpen(true);
          }}
        >
          选择{p.label} · 已选 {p.selected.length} 项
        </Button>
      )}
      {!p.all && (
        <Typography.Text
          type="secondary"
          ellipsis={{ tooltip: p.selected.join("、") }}
        >
          {p.selected.join("、")}
        </Typography.Text>
      )}
      <Modal
        title={"选择" + p.label}
        open={open}
        width={720}
        onCancel={() => setOpen(false)}
        okText={"确定（" + draft.length + "/20）"}
        okButtonProps={{ disabled: !draft.length }}
        cancelText="取消"
        onOk={() => {
          p.onChange(draft);
          setOpen(false);
        }}
      >
        <Flex vertical gap={12}>
          <Typography.Text type="secondary">
            {p.directory?.length
              ? p.ths
                ? "同花顺本地目录"
                : "东方财富本地目录"
              : p.ths
                ? "请先采集同花顺目录，或输入准确名称"
                : "暂无本地目录，以下为参考名称"}{" "}
            · 同类手选名单共用，最多 20 项
          </Typography.Text>
          <Input.Search
            allowClear
            aria-label={"搜索" + p.label}
            placeholder="搜索名称，或输入完整名称添加"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onSearch={() => {
              if (valid && !draft.includes(key) && draft.length < 20) {
                toggle(key);
                setQuery("");
              }
            }}
            enterButton="添加"
          />
          <Flex wrap gap={4} align="center">
            {draft.map((n) => (
              <Tag
                key={n}
                closable
                onClose={(e) => {
                  e.preventDefault();
                  toggle(n);
                }}
              >
                {n}
              </Tag>
            ))}
            <Button
              size="small"
              type="link"
              disabled={!draft.length}
              onClick={() => setDraft([])}
            >
              清空已选
            </Button>
          </Flex>
          <div
            style={{
              maxHeight: "42vh",
              overflowY: "auto",
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit,minmax(145px,1fr))",
              gap: 10,
            }}
          >
            {options.map((n) => (
              <Checkbox
                key={n}
                checked={draft.includes(n)}
                disabled={
                  !draft.includes(n) &&
                  (draft.length >= 20 ||
                    !/^[一-鿿a-zA-Z0-9Ⅰ-Ⅻ +&()（）._/-]{1,32}$/.test(n))
                }
                onChange={() => toggle(n)}
              >
                {n}
              </Checkbox>
            ))}
            {!options.length && (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={
                  valid ? "没有匹配项，可添加自定义名称" : "请输入有效名称"
                }
              />
            )}
          </div>
        </Flex>
      </Modal>
    </Flex>
  );
}
