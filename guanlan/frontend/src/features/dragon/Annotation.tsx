import { seatAlias, seatType, seatTypes } from "./seatType";
import { Form, Select, InputNumber, Input, Button, Tag } from "antd";
import { useMutation } from "@tanstack/react-query";
import { request } from "../../api";
export type Alias = {
  code: string;
  label: string;
  evidence: string;
  since: string;
  until_day: string;
  confidence: number;
};
export function Annotation({
  code,
  day,
  alias,
  reload,
}: {
  code: string;
  day: string;
  alias?: Alias;
  reload: () => void;
}) {
  const save = useMutation({
    mutationFn: (values: Alias) =>
      request("dragon/alias", "PUT", { ...values, code }),
    onSuccess: reload,
  });
  return (
    <Form
      layout="inline"
      initialValues={
        alias
          ? {
              kind: seatType(alias.label),
              label: seatAlias(alias.label),
              since: alias.since,
              until_day: alias.until_day,
              evidence: alias.evidence,
              confidence: alias.confidence,
            }
          : { since: day, until_day: day, confidence: 50 }
      }
      onFinish={({ kind, ...v }) =>
        save.mutate({
          ...v,
          label: kind ? kind + "：" + v.label.trim() : v.label.trim(),
        })
      }
    >
      <Form.Item name="kind" label="类型">
        <Select
          aria-label="标注类型"
          allowClear
          placeholder="未标注"
          style={{ width: 110 }}
          options={seatTypes.map((value) => ({ value, label: value }))}
        />
      </Form.Item>
      <Form.Item
        name="label"
        label="游资名或机构简称"
        dependencies={["kind"]}
        rules={[
          { required: true, whitespace: true },
          ({ getFieldValue }) => ({
            validator(_, value) {
              if (seatType(value?.trim()))
                return Promise.reject(
                  new Error("请在类型中选择类别，不要在名称中重复填写"),
                );
              const limit = 60 - (getFieldValue("kind")?.length ?? -1) - 1;
              if (value?.trim().length > limit)
                return Promise.reject(new Error(`名称最多 ${limit} 字`));
              return Promise.resolve();
            },
          }),
        ]}
      >
        <Input placeholder="请输入名称" maxLength={60} />
      </Form.Item>
      <Form.Item name="evidence" label="依据" rules={[{ required: true }]}>
        <Input maxLength={300} />
      </Form.Item>
      <Form.Item
        name="confidence"
        label="置信度（%）"
        rules={[{ required: true }]}
      >
        <InputNumber precision={0} min={0} max={100} />
      </Form.Item>
      <Form.Item name="since" label="起始" rules={[{ required: true }]}>
        <Input type="date" />
      </Form.Item>
      <Form.Item name="until_day" label="截至" rules={[{ required: true }]}>
        <Input type="date" />
      </Form.Item>
      <Button htmlType="submit" loading={save.isPending}>
        保存标注
      </Button>
      {save.isSuccess && <Tag color="green">已保存</Tag>}
      {save.isError && <Tag color="red">保存失败，请核对日期</Tag>}
    </Form>
  );
}
