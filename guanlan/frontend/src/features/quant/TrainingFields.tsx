import { useFactorLabel } from "./FactorLabels";
import { useQueryClient } from "@tanstack/react-query";
import { option, type Recipe } from "./Recipes";
import { Alert, Button, Card, Flex, Form, Input, Select, Space } from "antd";
import { number, required } from "./Fields";
/** 训练参数和固定分段共同使用当前实验表单。 */
export function TrainingFields({
  base,
  dataset = false,
  keys,
  fixed,
  setFixed,
}: {
  base: string[];
  dataset?: boolean;
  keys: string[];
  fixed: boolean;
  setFixed: (v: boolean) => void;
}) {
  const label = useFactorLabel();
  const form = Form.useFormInstance();
  const sets =
    useQueryClient()
      .getQueryData<{ recipes?: Recipe[] }>(["quant"])
      ?.recipes?.filter((x) => x.kind === "因子组合") ?? [];
  const algorithm = Form.useWatch(["learning", "algorithm"], form);
  return (
    <>
      <Card
        size="small"
        title="特征与标签 · feature / label"
        extra={
          <Space>
            <Button
              size="small"
              onClick={() => form.setFieldValue(["learning", "features"], base)}
            >
              基础 20 项
            </Button>
            {["Alpha158", "Alpha360"].map((label, i) => (
              <Button
                key={label}
                size="small"
                onClick={() =>
                  form.setFieldValue(
                    ["learning", "features"],
                    keys.filter((k) =>
                      i
                        ? k.startsWith("A360.")
                        : !k.includes(".") && !k.startsWith("alpha"),
                    ),
                  )
                }
              >
                {label}
              </Button>
            ))}
          </Space>
        }
      >
        {sets.length > 0 && (
          <Select
            placeholder="从因子组合载入"
            style={{ width: 260 }}
            options={sets.map(option)}
            onChange={(id) =>
              form.setFieldValue(
                ["learning", "features"],
                sets.find((x) => x.id === id)!.body.features,
              )
            }
          />
        )}
        <Form.Item
          label="输入因子 · 按列顺序保存"
          name={["learning", "features"]}
          rules={required}
        >
          <Select
            mode="multiple"
            optionFilterProp="label"
            optionLabelProp="value"
            showSearch
            allowClear
            maxTagCount={6}
            maxCount={360}
            options={keys.filter((k) => !k.startsWith("dragon.")).map(label)}
          />
        </Form.Item>
        <Flex gap={18} wrap>
          <Form.Item name={["learning", "transform"]} label="截面处理">
            <Select
              style={{ width: 140 }}
              options={["原始", "MAD", "标准化", "行业中性", "市值中性"].map(
                (value) => ({ value }),
              )}
            />
          </Form.Item>
          <Form.Item name={["learning", "missing"]} label="缺失处理">
            <Select
              style={{ width: 140 }}
              options={["剔除", "截面中位数"].map((value) => ({ value }))}
            />
          </Form.Item>
          <Form.Item
            label="预测目标"
            name={["learning", "target"]}
            rules={required}
          >
            <Select
              style={{ width: 210 }}
              options={[
                { value: "excess", label: "同池等权超额收益" },
                { value: "return", label: "绝对收益率" },
                {
                  value: "up",
                  label: "上涨概率",
                  disabled: algorithm === "Ridge",
                },
              ]}
            />
          </Form.Item>
          {number("次日开盘至 T+N 收盘", ["learning", "horizon"], 1, 60)}
        </Flex>
      </Card>
      {!dataset && (
        <Card size="small" title="学习器 · task.model">
          <Flex gap={18} wrap>
            <Form.Item
              label="模型系列"
              name={["learning", "series"]}
              rules={[
                {
                  required: true,
                  pattern: /^[\p{L}\p{N}_-]{1,32}$/u,
                  message: "使用中英文、数字、下划线或短横线",
                },
              ]}
            >
              <Input maxLength={32} />
            </Form.Item>
            <Form.Item label="算法" name={["learning", "algorithm"]}>
              <Select
                style={{ width: 150 }}
                options={["LightGBM", "Ridge", "CatBoost", "XGBoost"].map(
                  (value) => ({ value }),
                )}
                onChange={(v) => {
                  if (
                    v === "Ridge" &&
                    form.getFieldValue(["learning", "target"]) === "up"
                  )
                    form.setFieldValue(["learning", "target"], "excess");
                }}
              />
            </Form.Item>
            {algorithm === "Ridge" ? (
              number("正则强度", ["learning", "alpha"], 0.001, 100000, 0.1)
            ) : (
              <>
                {number(
                  "学习率 learning_rate",
                  ["learning", "learning_rate"],
                  0.001,
                  1,
                  0.01,
                )}
                {algorithm === "LightGBM" &&
                  number(
                    "叶节点 num_leaves",
                    ["learning", "num_leaves"],
                    2,
                    256,
                  )}
                {number(
                  "树数量 num_boost_round",
                  ["learning", "trees"],
                  5,
                  500,
                )}
                {number("最大深度 max_depth", ["learning", "depth"], 2, 12)}
              </>
            )}
          </Flex>
        </Card>
      )}
      <Card
        size="small"
        title="样本分段 · dataset.kwargs.segments"
        extra={
          <Select
            aria-label="分段模式"
            style={{ width: 210 }}
            value={fixed ? "fixed" : "rolling"}
            options={[
              { value: "rolling", label: "滚动前推 · RollingGen" },
              { value: "fixed", label: "固定 · train / valid / test" },
            ]}
            onChange={(v) => {
              setFixed(v === "fixed");
              form.setFieldValue(["learning", "segments"], undefined);
            }}
          />
        }
      >
        <Flex gap={16} wrap>
          {fixed ? (
            ["train", "valid", "test"].map((key, index) => (
              <Space key={key}>
                {[0, 1].map((i) => (
                  <Form.Item
                    preserve={false}
                    key={i}
                    rules={required}
                    label={
                      ["训练", "验证", "测试"][index] + (i ? "结束" : "开始")
                    }
                    name={["learning", "segments", key, i]}
                  >
                    <Input type="date" />
                  </Form.Item>
                ))}
              </Space>
            ))
          ) : (
            <>
              {number("首段训练占比 %", ["learning", "train_pct"], 40, 80)}
              {number("验证折数", ["learning", "folds"], 2, 5)}
            </>
          )}
          {!dataset && number("评估前 K 名", ["rules", "limit"], 1, 50)}
          {!dataset &&
            number("模型有效天数 · 0 不限", ["learning", "max_age"], 0, 3650)}
        </Flex>
        {!dataset && (
          <Alert message="SignalRecord 保存样本外信号，SigAnaRecord 评估 Rank IC。各段剔除重叠标签。至少 60 个有效交易日，每日 30 只。自动重训只生成候选版本。" />
        )}
      </Card>
    </>
  );
}
