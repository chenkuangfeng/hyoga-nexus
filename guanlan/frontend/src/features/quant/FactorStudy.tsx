import { UniverseFields } from "./UniverseFields";
import {
  Button,
  Flex,
  Form,
  Input,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import { FeaturePicker } from "./FeaturePicker";
import { number, required } from "./Fields";
import { shortName } from "./featureCatalog";

const prompts = [
  "创建一个近五日主力净流入占总市值排名高、同期涨幅排名低的因子，说明计算口径和风险。",
  "用3、5、10、20日窗口生成资金与涨幅背离候选，提交挖掘和消融实验，等结果出来后解释，暂不保存。",
  "对比 ROC5、ROC20 的近期 Rank IC 与历史基期，说明是否发生方向反转。",
];

/** 对话由已绑定技能的 Nexus 智能体承接，浏览器使用个人会话查看或复验候选。 */
export function FactorStudy({
  page,
  features,
  version,
  submit,
  pending,
}: {
  page: string;
  features?: string[];
  version?: number;
  submit: (values: object) => void;
  pending: boolean;
}) {
  const diagnostic = page === "diagnostic",
    mine = page === "mine",
    monitor = page === "monitor";
  return (
    <Flex vertical gap={14}>
      {mine && (
        <div>
          <Typography.Title level={5}>在 Nexus 对话创建</Typography.Title>
          <Typography.Paragraph>
            选择已绑定 guanlan-factor
            技能与观澜研究工具的智能体，将示例复制到对话。保存后在因子中心按编号检索，挖掘实验可在本页查看。
          </Typography.Paragraph>
          {prompts.map((p) => (
            <Typography.Paragraph key={p} copyable>
              {p}
            </Typography.Paragraph>
          ))}
          <Typography.Text strong>本地候选复验</Typography.Text>
        </div>
      )}
      <Form
        layout="vertical"
        initialValues={{
          learning: {
            features: features ?? ["ROC5", "ROC20", "MA20"],
            train_pct: 60,
          },
          rules: { amount: 10000, include_bj: false },
          days: 300,
          horizon: 5,
        }}
        onFinish={(v) => {
          if (diagnostic) {
            v.learning.horizon = v.horizon;
          }
          submit({ ...v, set_id: version, end: v.end || null });
        }}
      >
        <UniverseFields research={diagnostic ? "diagnostic" : "factor"} />
        <Form.Item
          label={diagnostic ? "待检查特征" : "研究因子（最多12列）"}
          name={["learning", "features"]}
          rules={required}
        >
          {version ? (
            <LockedColumns />
          ) : (
            <FeaturePicker limit={diagnostic ? 360 : 12} />
          )}
        </Form.Item>
        <Flex wrap gap={12}>
          {number("历史交易日", "days", 85, 1260)}
          {number("预测周期", "horizon", 1, 60)}
          {number(
            "20 日均成交额下限（万元）",
            ["rules", "amount"],
            0,
            10000000,
          )}
          <Form.Item
            name={["rules", "include_bj"]}
            label="含北交所"
            valuePropName="checked"
          >
            <Switch />
          </Form.Item>
          <Form.Item name="end" label="截止日">
            <Input type="date" />
          </Form.Item>
          {diagnostic &&
            number("初始训练比例 %", ["learning", "train_pct"], 40, 80)}
        </Flex>
        <Button type="primary" loading={pending} htmlType="submit">
          {diagnostic
            ? "检查特征质量"
            : monitor
              ? "检查近期表现"
              : mine
                ? "运行候选消融"
                : "对比因子"}
        </Button>
      </Form>
    </Flex>
  );
}
function LockedColumns({ value = [] }: { value?: string[] }) {
  return (
    <Typography.Paragraph ellipsis={{ rows: 3, expandable: true }}>
      {value.map(shortName).join("、")}
    </Typography.Paragraph>
  );
}
type Period = {
  n: number;
  coverage: number | null;
  ic: number | null;
  icir: number | null;
  turnover: number | null;
  positive: number | null;
  spread: number | null;
  layers: (number | null)[];
};
type Stat = {
  key: string;
  alias?: string;
  warning?: string;
  status: string;
  development: Period;
  holdout: Period;
  increment?: number;
  removed?: number;
};
export type StudyData = {
  rows: Stat[];
  tried: number;
  boundary: string;
  through: string;
  horizon: number;
  weighted?: Period;
  combination?: number;
};
const fmt = (n?: number | null) => (n == null ? "—" : n.toFixed(4));
const pct = (n?: number | null) =>
  n == null ? "—" : (n * 100).toFixed(2) + "%";
/** 区分开发与留出段，缺失值不按零参与展示或排序。 */
export function StudyReport({ data, mode }: { data: StudyData; mode: string }) {
  const monitor = mode === "monitor",
    mine = mode === "mine";
  const a = monitor ? "基期" : "开发段",
    b = monitor ? "近期" : "留出段";
  return (
    <Flex vertical gap={12}>
      <Typography.Text>
        尝试 {data.tried} 项 · {b}从 {data.boundary} 起 · 截止 {data.through} ·
        T+1 开盘至 T+{data.horizon} 收盘
      </Typography.Text>
      {data.weighted && (
        <Typography.Text strong>
          组合原始权重 · {b} Rank IC {fmt(data.weighted.ic)} · ICIR{" "}
          {fmt(data.weighted.icir)} · 高低组收益差 {pct(data.weighted.spread)} ·
          有效 {data.weighted.n} 日
        </Typography.Text>
      )}
      {mine && (
        <Typography.Text>
          开发段决定方向，按同一组样本计算留出段等权秩组合 Rank IC{" "}
          {fmt(data.combination)}。增量为完整组合减去移除此列后的 Rank
          IC。重复别名只计一次。
        </Typography.Text>
      )}
      {monitor && (
        <Typography.Text>
          近期取最后 20 个可结算交易日。方向相反或绝对 Rank IC
          低于基期一半时标记，供人工复查。
        </Typography.Text>
      )}
      <Table<Stat>
        rowKey="key"
        size="small"
        pagination={false}
        scroll={{ x: 960 }}
        dataSource={data.rows}
        expandable={{
          expandedRowRender: (r) => (
            <Flex vertical>
              {[r.development, r.holdout].map((s, i) => (
                <span key={i}>
                  {i ? b : a} · 有效 {s.n} 日 · 覆盖 {pct(s.coverage)} · 正 IC
                  比例 {pct(s.positive)} · 五组平均收益（低到高）{" "}
                  {s.layers.map(pct).join(" / ")}
                </span>
              ))}
              <Typography.Text type="secondary">
                {r.key} {r.warning} {r.alias && "同义列 " + r.alias}
              </Typography.Text>
            </Flex>
          ),
        }}
        columns={[
          { title: "因子", render: (_, r) => shortName(r.key) },
          { title: a + " Rank IC", render: (_, r) => fmt(r.development.ic) },
          { title: b + " Rank IC", render: (_, r) => fmt(r.holdout.ic) },
          { title: b + " ICIR", render: (_, r) => fmt(r.holdout.icir) },
          { title: "高低组收益差", render: (_, r) => pct(r.holdout.spread) },
          { title: "高组日换手", render: (_, r) => pct(r.holdout.turnover) },
          ...(mine
            ? [
                {
                  title: "移除后",
                  render: (_: unknown, r: Stat) => fmt(r.removed),
                },
                {
                  title: "增量",
                  render: (_: unknown, r: Stat) => fmt(r.increment),
                },
              ]
            : []),
          {
            title: "检查",
            render: (_, r) => (
              <Tag color={r.status === "未触发" ? "default" : "orange"}>
                {r.status}
              </Tag>
            ),
          },
        ]}
      />
    </Flex>
  );
}
