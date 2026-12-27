import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Flex,
  Input,
  InputNumber,
  Select,
  Space,
} from "antd";
import {
  Grid,
  download,
  Hint,
  type Index,
  type Outcome,
  type Rule,
  type Report,
} from "./shared";

type Save = (data: Rule) => void;

/** 当前登记与历史快照隔离。撤销、暂停和修改产生新记录。 */
export function Records({
  kind,
  index,
  save,
  r,
}: {
  kind: string;
  index: Index;
  save: Save;
  r?: Report;
}) {
  const initial = {
    kind,
    label: "",
    text: "",
    active: true,
    group: "",
    threshold: 0,
    status: "预计",
  };
  const [entry, setEntry] = useState<Rule>(initial);
  const patch = (value: Partial<Rule>) => setEntry({ ...entry, ...value });
  const event = kind === "event";
  const watch = kind === "watch";
  return (
    <Flex vertical gap="middle">
      {event && r && (
        <Card title="当时已知的催化日历">
          <Grid
            rows={r.calendar}
            fields={{
              known: "登记日期",
              scheduled: "计划日期",
              label: "事件",
              symbol: "证券",
              group: "关联题材",
              status: "状态",
              text: "说明",
            }}
          />
        </Card>
      )}
      <Card
        title={
          event
            ? "登记事件与修订"
            : watch
              ? "关注与阈值"
              : kind === "tag"
                ? "席位标签与别名"
                : "个人笔记"
        }
      >
        <Flex vertical gap="small">
          <Flex wrap gap="small">
            <Input
              style={{ width: 210 }}
              placeholder={
                event ? "事件名称" : kind === "note" ? "笔记标题" : "席位代码"
              }
              value={entry.label}
              onChange={(e) => patch({ label: e.target.value })}
            />
            <Input
              style={{ width: 200 }}
              placeholder={event ? "关联题材" : "分组或标签"}
              value={entry.group}
              onChange={(e) => patch({ group: e.target.value })}
            />
            {watch && (
              <InputNumber
                aria-label="提醒净额绝对值"
                addonBefore="阈值"
                min={0}
                value={entry.threshold}
                onChange={(v) => patch({ threshold: v ?? 0 })}
              />
            )}
            {event && (
              <>
                <Input
                  style={{ width: 165 }}
                  placeholder="证券如 SH.600519"
                  value={entry.symbol ?? ""}
                  onChange={(e) =>
                    patch({ symbol: e.target.value || undefined })
                  }
                />
                <Input
                  type="date"
                  aria-label="计划日"
                  style={{ width: 165 }}
                  value={entry.scheduled ?? ""}
                  onChange={(e) =>
                    patch({ scheduled: e.target.value || undefined })
                  }
                />
                <Select
                  aria-label="事件状态"
                  value={entry.status}
                  options={["预计", "已发生", "延期", "取消", "澄清"].map(
                    (value) => ({ value }),
                  )}
                  onChange={(status) => patch({ status })}
                />
                <Input
                  placeholder="原文链接"
                  value={entry.url ?? ""}
                  onChange={(e) => patch({ url: e.target.value })}
                />
              </>
            )}
          </Flex>
          <Input.TextArea
            placeholder={
              kind === "tag" ? "历史别名、来源、可信度及审核依据" : "说明或笔记"
            }
            value={entry.text}
            onChange={(e) => patch({ text: e.target.value })}
          />
          <Space>
            <Button
              type="primary"
              disabled={!entry.label.trim()}
              onClick={() => save({ ...entry, active: true })}
            >
              保存记录
            </Button>
            <Button onClick={() => setEntry(initial)}>清空</Button>
          </Space>
          <Hint type="secondary">
            同名记录追加修订。新记录从登记日起生效，重新生成复盘后可见。
          </Hint>
          <Grid
            rows={index.records.filter((x) => x.kind === kind)}
            fields={{
              label: "名称或代码",
              group: "分组",
              text: "说明",
              known: "登记日",
              ...(watch ? { threshold: "阈值" } : {}),
              ...(event ? { scheduled: "计划日", status: "状态" } : {}),
              active: "启用",
            }}
            action={(row) => (
              <Space>
                <Button onClick={() => setEntry(row)}>编辑</Button>
                <Button onClick={() => save({ ...row, active: !row.active })}>
                  {row.active ? "停用" : "恢复"}
                </Button>
              </Space>
            )}
          />
        </Flex>
      </Card>
    </Flex>
  );
}

const defaults = {
  stage: "",
  theme: "",
  phase: "",
  role: "",
  code: "",
  min: null as number | null,
  level: null as number | null,
  top: null as number | null,
  watch: false,
};

/** 只以本次快照可见字段筛选。后续表现由独立揭晓请求读取。 */
export function Study({
  r,
  id,
  index,
  save,
  judge,
  reveal,
  outcome,
}: {
  r: Report;
  id: number;
  index: Index;
  save: Save;
  judge: (data: object) => void;
  reveal: (id: number) => void;
  outcome: Outcome | null;
}) {
  const [filter, setFilter] = useState(defaults);
  const [note, setNote] = useState("");
  const [title, setTitle] = useState("");
  const patch = (v: Partial<typeof defaults>) => setFilter({ ...filter, ...v });
  const fields = {
    stage: "情绪阶段",
    theme: "题材",
    phase: "题材周期",
    role: "角色",
    code: "席位代码",
  };
  const rows = r.stocks.filter((s) => {
    if (
      (filter.stage && filter.stage !== r.stage) ||
      (filter.level != null && s.level !== filter.level) ||
      (filter.role && !s.roles?.includes(filter.role))
    )
      return false;
    if (
      (filter.theme || filter.phase || filter.top != null) &&
      !r.themes.some(
        (t) =>
          s.themes?.includes(t.key) &&
          (!filter.theme ||
            t.name?.includes(filter.theme) ||
            t.key === filter.theme) &&
          (!filter.phase || t.stage === filter.phase) &&
          (filter.top == null || (t.top != null && t.top <= filter.top / 100)),
      )
    )
      return false;
    if (filter.code || filter.watch || filter.min != null)
      return r.seats.some(
        (x) =>
          x.window === "单日" &&
          x.symbol === s.key &&
          x.code &&
          (!filter.code || x.code === filter.code) &&
          (!filter.watch || x.watched) &&
          (filter.min == null || (x.net != null && x.net >= filter.min)),
      );
    return true;
  });
  return (
    <Flex vertical gap="middle">
      <Card title="联合条件选股">
        <Flex vertical gap="middle">
          <Flex wrap gap="small">
            {Object.entries(fields).map(([k, label]) => (
              <Input
                key={k}
                style={{ width: 150 }}
                placeholder={label}
                value={filter[k as keyof typeof fields]}
                onChange={(e) => patch({ [k]: e.target.value })}
              />
            ))}
            <InputNumber
              placeholder="板数"
              min={1}
              value={filter.level}
              onChange={(level) => patch({ level })}
            />
            <InputNumber
              placeholder="题材前 %"
              min={1}
              max={100}
              value={filter.top}
              onChange={(top) => patch({ top })}
            />
            <InputNumber
              style={{ width: 170 }}
              placeholder="席位最低净额（元）"
              value={filter.min}
              onChange={(min) => patch({ min })}
            />
            <Checkbox
              checked={filter.watch}
              onChange={(e) => patch({ watch: e.target.checked })}
            >
              仅当时关注
            </Checkbox>
            <Button onClick={() => setFilter(defaults)}>重置</Button>
          </Flex>
          <Flex wrap gap="small">
            <Input
              placeholder="条件名称"
              style={{ width: 160 }}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <Button
              disabled={!title.trim()}
              onClick={() =>
                save({
                  kind: "filter",
                  label: title,
                  text: JSON.stringify(filter),
                })
              }
            >
              保存条件
            </Button>
            {index.records
              .filter((x) => x.kind === "filter" && x.active)
              .map((x) => (
                <Button
                  key={x.label}
                  onClick={() => {
                    try {
                      setFilter({ ...defaults, ...JSON.parse(x.text!) });
                    } catch {
                      setFilter(defaults);
                    }
                  }}
                >
                  {x.label}
                </Button>
              ))}
            <Button
              onClick={() => download("选股-" + id, { id, filter, rows })}
            >
              导出 {rows.length} 个样本
            </Button>
          </Flex>
          <Grid
            rows={rows}
            fields={{
              key: "证券",
              themes: "题材",
              roles: "角色",
              level: "板数",
              score: "热度",
              version: "版本",
            }}
          />
          <Input.TextArea
            placeholder="先写下当时判断与风险，再保存案例"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <Button
            type="primary"
            disabled={!note.trim() || !rows.length || rows.length > 500}
            onClick={() =>
              judge({
                judgment: note,
                criteria: JSON.stringify(filter),
                symbols: rows.map((x) => x.key),
              })
            }
          >
            冻结判断与样本（最多 500 只）
          </Button>
        </Flex>
      </Card>
      <Card title="本版案例">
        <Grid
          rows={index.cases.filter((c) => c.snapshot_id === id)}
          fields={{
            id: "案例",
            judgment: "判断",
            symbols: "样本",
            revealed_at: "揭晓时间",
          }}
          action={(row) => (
            <Button onClick={() => reveal(row.id)}>
              {row.revealed_at ? "查看结果" : "揭晓表现"}
            </Button>
          )}
        />
        {outcome && (
          <>
            <Alert
              type="info"
              description={
                "同期指数 " +
                (outcome.benchmark ?? "无可用基准") +
                "。分层可重叠，不能相加。"
              }
              message="事件收益按日涨跌幅复合。开盘模拟按次日开盘估算，剔除一字行情，未计交易费用和实际成交约束。缺失样本单列。"
            />
            <Grid
              rows={outcome.summary}
              fields={{
                period: "T +",
                valid: "有效样本",
                average: "平均收益%",
                group: "分层",
                missing: "缺失",
                median: "收益中位%",
                positive: "正收益率%",
                excess: "平均超额%",
                worst: "最低收益%",
              }}
            />
            <Grid
              rows={outcome.samples}
              fields={{
                symbol: "证券",
                period: "T +",
                gain: "事件收益%",
                simulation: "开盘模拟%",
                benchmark: "基准%",
                excess: "超额%",
                opening: "次日开盘%",
                adverse: "最大不利%",
                basis: "口径",
                reason: "缺口",
              }}
            />
            <Button onClick={() => download("事件研究-" + id, outcome)}>
              导出研究结果
            </Button>
          </>
        )}
      </Card>
    </Flex>
  );
}
