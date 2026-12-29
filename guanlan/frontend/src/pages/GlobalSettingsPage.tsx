import {
  App,
  Alert,
  Button,
  Card,
  Form,
  InputNumber,
  Space,
  Spin,
  Typography,
} from "antd";
import { useQuery, useMutation } from "@tanstack/react-query";
import { queryClient, request } from "../api";

type Windows = { dragon_days: number; pick_days: number };
const path = "global-settings/pools";

/** 每组全局配置单独保存，避免覆盖其他组的设置。 */
export function GlobalSettingsPage() {
  const { message } = App.useApp();
  const q = useQuery({
    queryKey: [path],
    queryFn: () => request<Windows>(path),
  });
  const save = useMutation({
    mutationFn: (values: Windows) => request<Windows>(path, "PUT", values),
    onSuccess: (data) => {
      queryClient.setQueryData([path], data);
      void queryClient.invalidateQueries({ queryKey: ["estimate"] });
      message.success("已保存，下次解析股票池时生效");
    },
    onError: (e) => message.error(e.message),
  });
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Typography.Title level={3}>全局配置</Typography.Title>
      <Card title="股票池范围">
        <Typography.Paragraph type="secondary">
          所有采集计划共用以下天数，按各市场开市日计算。只影响已勾选的股票池，多个名单自动去重。
        </Typography.Paragraph>
        {q.isError ? (
          <Alert
            type="error"
            message={q.error.message}
            action={<Button onClick={() => q.refetch()}>重试</Button>}
          />
        ) : !q.data ? (
          <Spin />
        ) : (
          <Form
            layout="vertical"
            initialValues={q.data}
            onFinish={save.mutate}
            disabled={save.isPending}
          >
            <Space wrap size="large">
              {(
                [
                  ["dragon_days", "龙虎榜"],
                  ["pick_days", "每日精选"],
                ] as const
              ).map(([name, label]) => (
                <Form.Item
                  key={name}
                  name={name}
                  label={label}
                  rules={[
                    {
                      required: true,
                      type: "integer",
                      min: 1,
                      max: 2147483647,
                      message: "请填写正整数",
                    },
                  ]}
                >
                  <InputNumber
                    aria-label={label + "交易日数"}
                    min={1}
                    precision={0}
                    prefix="近"
                    suffix="个交易日"
                    style={{ width: 190 }}
                  />
                </Form.Item>
              ))}
            </Space>
            <Typography.Paragraph type="secondary">
              待结算股票单独勾选，不受精选天数限制。补齐使用同一股票池，历史浏览及各项回溯年限保持不变。
            </Typography.Paragraph>
            <Button type="primary" htmlType="submit" loading={save.isPending}>
              保存全局配置
            </Button>
          </Form>
        )}
      </Card>
    </Space>
  );
}
