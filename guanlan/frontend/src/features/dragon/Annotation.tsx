import { Form, InputNumber, Input, Button, Tag } from "antd";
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
              label: alias.label,
              since: alias.since,
              until_day: alias.until_day,
              evidence: alias.evidence,
              confidence: alias.confidence,
            }
          : { since: day, until_day: day, confidence: 50 }
      }
      onFinish={(v) => save.mutate(v)}
    >
      <Form.Item name="label" label="研究别名" rules={[{ required: true }]}>
        <Input placeholder="游资：网名 或其他别名" maxLength={60} />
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
