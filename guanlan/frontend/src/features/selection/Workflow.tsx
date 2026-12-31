import { useEffect, useState } from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Flex,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Select,
  Steps,
  Tag,
} from "antd";
import { useMutation } from "@tanstack/react-query";
import { request } from "../../api";
import { useWork, factors } from "../shared/work";
import { Results, type Pick } from "../picks/Results";

type Spec = {
  mode: string;
  screens: number[];
  logic: string;
  priority: string;
  minimum: number;
  validation?: number;
  factors: number[];
  at: string;
  automatic: boolean;
  publish: boolean;
};
const modes: Record<string, string> = {
  normal: "普通量化",
  joint: "联合筛选",
  event: "龙虎榜专项",
};
/** 显式保存计划，手动试跑只执行已冻结的版本。 */
export function Workflow({ history = false }: { history?: boolean }) {
  const [id, setId] = useState<number>(),
    [version, setVersion] = useState<number>();
  const { list, details, experiments, options, run } = useWork<{
    items: Pick[];
    total: number;
    counts: Record<string, number>;
  }>("pick", id);
  const [form] = Form.useForm<Spec>();
  const auto = Form.useWatch("automatic", form);
  const { message } = App.useApp();
  const plans = list.data?.plans ?? [];
  const current = plans.find((p) => p.id === version) ?? plans[0];
  useEffect(() => {
    if (current)
      form.setFieldsValue({
        ...current.spec,
        validation: current.spec.validation ?? undefined,
        automatic: current.active,
        factors: Object.values(current.spec.factors).map((f) => f.id),
      });
  }, [current?.id, form]);
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: Spec }) =>
      request<{ id: number }>(path, "POST", body),
    onSuccess: async (r, { path, body }) => {
      await list.refetch();
      if (body) setVersion(r?.id);
      else if (path.endsWith("/runs")) setId(r?.id);
      message.success(
        body
          ? "已保存新版本"
          : path.endsWith("publish")
            ? "已正式发布"
            : "操作已提交",
      );
    },
    onError: (e) => message.error(e.message),
  });
  const result = run?.state === "done" ? details.data?.result : null;
  const problem = run?.problem || list.error?.message || details.error?.message;
  return (
    <Flex vertical gap={16}>
      {!history && (
        <Card title="智能选股流程" extra={<Tag>AI 分析 · 待接入</Tag>}>
          <Steps
            size="small"
            current={-1}
            items={[
              "数据检查",
              "策略初筛",
              "龙虎榜量化",
              "深度量化",
              "最终风控",
            ].map((title) => ({ title }))}
          />
          <Form
            form={form}
            layout="vertical"
            style={{ marginTop: 24 }}
            initialValues={{
              mode: "normal",
              minimum: 0,
              factors: [],
              at: "18:30",
              automatic: false,
              publish: false,
            }}
            onFinish={(body) =>
              change.mutate({ path: "selection/workflows", body })
            }
          >
            <Flex gap={16} wrap>
              <Form.Item label="流程模板" name="mode">
                <Select
                  style={{ width: 160 }}
                  options={Object.entries(modes).map(([value, label]) => ({
                    value,
                    label,
                  }))}
                />
              </Form.Item>
              <Form.Item
                label="策略验证 · 未选时仅可试跑当前双策略"
                name="validation"
              >
                <Select
                  allowClear
                  style={{ width: 300 }}
                  placeholder="选择通过独立测试的版本"
                  options={experiments
                    .filter((x) => x.passed)
                    .map((x) => ({
                      value: x.id,
                      label:
                        "#" +
                        x.id +
                        " · " +
                        x.through +
                        (x.bj ? " 沪深京" : " 沪深"),
                    }))}
                />
              </Form.Item>
              <Form.Item label="附加条件策略 · 保存时冻结规则" name="screens">
                <Select
                  style={{ minWidth: 240 }}
                  mode="multiple"
                  maxCount={5}
                  options={list.data?.screens?.map((s) => ({
                    label: s.name,
                    value: s.id,
                  }))}
                  placeholder="可选，最多五个"
                />
              </Form.Item>
              <Form.Item label="命中方式" name="logic">
                <Select
                  style={{ width: 130 }}
                  options={[
                    { value: "any", label: "任意命中" },
                    { value: "all", label: "全部命中" },
                  ]}
                />
              </Form.Item>
              <Form.Item label="联合排序优先级" name="priority">
                <Select
                  style={{ width: 190 }}
                  options={[
                    { value: "event", label: "龙虎榜 → 量化分" },
                    { value: "quant", label: "量化分 → 龙虎榜" },
                  ]}
                />
              </Form.Item>
              <Form.Item
                label="深度量化 · 同市场同方向检验通过的因子"
                name="factors"
              >
                <Select
                  mode="multiple"
                  maxCount={8}
                  style={{ minWidth: 280 }}
                  options={factors(experiments)}
                  placeholder="留空沿用规则排序"
                />
              </Form.Item>
              <Form.Item label="最低量化分" name="minimum">
                <InputNumber min={0} max={100} />
              </Form.Item>
            </Flex>
            <Flex align="center" gap={16} wrap>
              <Form.Item name="automatic" valuePropName="checked">
                <Checkbox>交易日定时运行</Checkbox>
              </Form.Item>
              <Form.Item name="at">
                <Input
                  aria-label="执行时间"
                  type="time"
                  min="18:00"
                  max="21:59"
                  disabled={!auto}
                />
              </Form.Item>
              <Form.Item name="publish" valuePropName="checked">
                <Checkbox disabled={!auto}>通过风控后自动发布</Checkbox>
              </Form.Item>
              <Form.Item>
                <Popconfirm
                  title="以此配置替换当前计划？关闭定时将停用原计划。"
                  onConfirm={() => form.submit()}
                >
                  <Button loading={change.isPending}>保存并应用配置</Button>
                </Popconfirm>
              </Form.Item>
            </Flex>
          </Form>
          <Flex gap={10} wrap>
            <Select
              style={{ minWidth: 285 }}
              placeholder="请先保存配置"
              value={current?.id}
              onChange={(v) => {
                setVersion(v);
                const p = plans.find((x) => x.id === v)!;
                form.setFieldsValue({
                  ...p.spec,
                  validation: p.spec.validation ?? undefined,
                  automatic: p.active,
                  factors: Object.values(p.spec.factors).map((x) => x.id),
                });
              }}
              options={plans.map((p) => ({
                value: p.id,
                label:
                  "#" +
                  p.id +
                  " · " +
                  modes[p.spec.mode] +
                  (p.active ? " · 定时 " + p.spec.at : " · 手动"),
              }))}
            />
            <Button
              type="primary"
              disabled={!current}
              loading={change.isPending}
              onClick={() =>
                change.mutate({
                  path: "selection/workflows/" + current?.id + "/runs",
                })
              }
            >
              运行已保存版本
            </Button>
          </Flex>
        </Card>
      )}
      <Card
        title="运行记录"
        extra={<Button onClick={() => list.refetch()}>刷新</Button>}
      >
        <Flex gap={12} wrap>
          <Select
            style={{ width: 260 }}
            value={run?.id}
            options={options}
            onChange={setId}
            placeholder="等待首次运行"
          />
          {run && ["queued", "running"].includes(run.state) && (
            <Button
              onClick={() =>
                change.mutate({ path: "workbench/runs/" + run.id + "/cancel" })
              }
            >
              取消任务
            </Button>
          )}
          {run?.state === "done" && !!details.data?.spec.validation && (
            <Popconfirm
              title="确认将这份名单发布到每日精选？"
              onConfirm={() =>
                change.mutate({ path: "selection/runs/" + run.id + "/publish" })
              }
            >
              <Button type="primary">确认发布</Button>
            </Popconfirm>
          )}
        </Flex>
        {run?.state === "running" && <p>正在处理 · {run.stage}</p>}
        {problem && <Alert message={problem} type="warning" />}
        {result && (
          <>
            <p>
              检查 {result.total} 只 · 候选 {result.items.length} 只 · 最终入选{" "}
              {result.items.filter((x) => !x.excluded).length} 只
            </p>
            <p>
              {Object.entries(result.counts)
                .map(([k, v]) => k + " " + v)
                .join(" · ")}
            </p>
            <Results
              preview
              rows={result.items.map((r) => ({ ...r, day: run?.day }))}
            />
          </>
        )}
      </Card>
    </Flex>
  );
}
