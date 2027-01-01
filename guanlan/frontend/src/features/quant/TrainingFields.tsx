import { FeaturePicker } from "./FeaturePicker";
import { FeatureDiagnostics } from "./FeatureDiagnostics";
import { Card, Flex, Form, Input, Select, Space } from "antd";
import { TargetFields } from "./TargetFields";
import { number, required } from "./Fields";
/** 训练参数和固定分段共同使用当前实验表单。 */
export function TrainingFields({
  fixed,
  setFixed,
}: {
  fixed: boolean;
  setFixed: (v: boolean) => void;
}) {
  const form = Form.useFormInstance();

  return (
    <>
      <Card
        size="small"
        title="特征与标签 · feature / label"
        extra={<FeatureDiagnostics />}
      >
        <Form.Item
          label="输入因子 · 按列顺序保存"
          name={["learning", "features"]}
          rules={required}
        >
          <FeaturePicker />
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
        </Flex>
        <TargetFields />
      </Card>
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
        </Flex>
      </Card>
    </>
  );
}
