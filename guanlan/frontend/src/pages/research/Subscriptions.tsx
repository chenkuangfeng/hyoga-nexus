import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Typography,
} from "antd";
import { request } from "../../api";
import {
  Demand,
  Plan,
  Dashboard,
  labels,
  opts,
  mb,
  layout,
  symbols,
} from "./model";

/** 显示按当前授权和容量计算的请求窗口，不触发外部访问。 */
export function Estimate({ plan }: { plan: Plan }) {
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Typography.Text>
        {plan.symbols} 只证券 · {plan.requests} 个请求窗口 · 预估{" "}
        {mb(plan.estimated_bytes)}，不含额外分页与重试
      </Typography.Text>
      {plan.issues.length > 0 && (
        <Alert
          type="warning"
          message={plan.issues.length + " 项缺口"}
          description={plan.issues
            .slice(0, 8)
            .map(([s, d, r]) => s + " " + d + " " + (labels[r] || r))
            .join("、")}
        />
      )}
      <Table
        size="small"
        scroll={{ x: 710 }}
        rowKey={(r) => [r.symbol, r.dataset, r.start, r.source].join("/")}
        dataSource={plan.items}
        pagination={{ pageSize: 8, hideOnSinglePage: true }}
        columns={[
          { title: "证券", dataIndex: "symbol" },
          { title: "数据集", dataIndex: "dataset" },
          { title: "来源", dataIndex: "source" },
          { title: "请求范围", render: (_, r) => r.start + " 至 " + r.end },
          {
            title: "状态",
            render: (_, r) =>
              r.blocked ? labels[r.blocked] || r.blocked : "待派发",
          },
        ]}
      />
    </Space>
  );
}

/** 保留模板逐项窗口，临时授权只接受明确的闭区间。 */
export function Editor({
  data,
  save,
}: {
  data: Dashboard;
  save: (v: Demand) => void;
}) {
  const [tier, setTier] = useState<Demand["tier"]>("light");
  const [name, setName] = useState("");
  const [codes, setCodes] = useState("");
  const [group, setGroup] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [datasets, setDatasets] = useState<string[]>(["日线"]);
  const [days, setDays] = useState(1095);
  const [custom, setCustom] = useState(false);
  const [auto, setAuto] = useState(false);
  const [source, setSource] = useState("auto");
  const temp = tier === "temporary";
  const spec: Demand = {
    tier,
    name: name.trim(),
    symbols: symbols(codes),
    ...(!temp && group.trim() ? { group: group.trim() } : {}),
    ...(temp ? { start, end } : {}),
    ...(temp || custom
      ? {
          template: {
            windows: Object.fromEntries(datasets.map((k) => [k, days])),
            automatic: !temp && auto,
            source,
          },
        }
      : {}),
  };
  const valid = Boolean(
    spec.name &&
    spec.symbols.length > 0 !== Boolean(spec.group) &&
    (!temp || (start && end && start <= end)) &&
    (!(custom || temp) || datasets.length),
  );
  const preview = useMutation({
    mutationFn: (v: Demand) => request<Plan>("research/preview", "POST", v),
  });
  return (
    <Card title="新增订阅或临时补采" size="small">
      <Form layout="vertical">
        <div style={layout}>
          <Form.Item label="名称">
            <Input
              aria-label="订阅名称"
              value={name}
              maxLength={80}
              onChange={(e) => setName(e.target.value)}
            />
          </Form.Item>
          <Form.Item label="跟踪层级">
            <Select
              aria-label="跟踪层级"
              value={tier}
              options={opts(["light", "deep", "temporary"])}
              onChange={setTier}
            />
          </Form.Item>
          <Form.Item
            label="证券代码"
            extra="每行一个或逗号分隔，支持含 symbol 列的 CSV"
          >
            <Input.TextArea
              aria-label="订阅证券代码"
              rows={3}
              value={codes}
              placeholder="SH.600519, HK.00700"
              onChange={(e) => setCodes(e.target.value)}
            />
            <input
              aria-label="导入证券 CSV"
              type="file"
              accept=".csv"
              onChange={async (e) => {
                const file = e.target.files?.[0];
                if (file) {
                  const lines = (await file.text()).trim().split(/\r?\n/);
                  const col = lines[0].split(",").indexOf("symbol");
                  setCodes(
                    lines
                      .slice(col >= 0 ? 1 : 0)
                      .map(
                        (line) =>
                          line
                            .split(",")
                            [Math.max(col, 0)]?.replaceAll('"', "") || "",
                      )
                      .join("\n"),
                  );
                }
              }}
            />
          </Form.Item>
          {!temp && (
            <Form.Item
              label="或跟踪指数、行业成分"
              extra="与证券代码二选一，使用历史成分的组 ID"
            >
              <Input
                aria-label="成分组 ID"
                value={group}
                onChange={(e) => setGroup(e.target.value)}
              />
            </Form.Item>
          )}
          {temp ? (
            <>
              <Form.Item label="授权起日">
                <Input
                  type="date"
                  value={start}
                  onChange={(e) => setStart(e.target.value)}
                />
              </Form.Item>
              <Form.Item label="授权止日">
                <Input
                  type="date"
                  value={end}
                  onChange={(e) => setEnd(e.target.value)}
                />
              </Form.Item>
            </>
          ) : (
            <Form.Item label="自定义模板">
              <Switch checked={custom} onChange={setCustom} />
            </Form.Item>
          )}
          {(temp || custom) && (
            <>
              <Form.Item label="数据集">
                <Select
                  mode="multiple"
                  value={datasets}
                  options={opts(data.datasets)}
                  onChange={setDatasets}
                />
              </Form.Item>
              <Form.Item label="数据源">
                <Select
                  value={source}
                  options={opts(["auto", ...data.providers])}
                  onChange={setSource}
                />
              </Form.Item>
              {!temp && (
                <>
                  <Form.Item label="回溯自然日">
                    <InputNumber
                      min={1}
                      max={7305}
                      value={days}
                      onChange={(v) => setDays(v || 1)}
                    />
                  </Form.Item>
                  <Form.Item label="自动同步">
                    <Switch checked={auto} onChange={setAuto} />
                  </Form.Item>
                </>
              )}
            </>
          )}
        </div>
      </Form>
      <Space wrap>
        <Button
          disabled={!valid}
          loading={preview.isPending}
          onClick={() => preview.mutate(spec)}
        >
          预估缺口
        </Button>
        <Popconfirm
          title={
            temp
              ? "授权指定范围补采，有效期七天？"
              : "保存订阅，按所选模板执行？"
          }
          onConfirm={() => save(spec)}
        >
          <Button type="primary" disabled={!valid}>
            保存授权
          </Button>
        </Popconfirm>
        {!temp && !custom && (
          <Typography.Text type="secondary">
            跟随{labels[tier]}模板 ·{" "}
            {data.options[tier].automatic ? "自动同步" : "手动派发"}
          </Typography.Text>
        )}
      </Space>
      {preview.isError && (
        <Alert type="error" message={preview.error.message} />
      )}
      {preview.data &&
        JSON.stringify(preview.variables) === JSON.stringify(spec) && (
          <Estimate plan={preview.data} />
        )}
    </Card>
  );
}
