import { Form, InputNumber } from "antd";
export const number = (
  label: string,
  name: string | string[],
  min: number,
  max: number,
  step = 1,
) => (
  <Form.Item label={label} name={name} rules={[{ required: true }]}>
    <InputNumber
      min={min}
      max={max}
      step={step}
      precision={step === 1 ? 0 : undefined}
    />
  </Form.Item>
);
export const required = [{ required: true }];
