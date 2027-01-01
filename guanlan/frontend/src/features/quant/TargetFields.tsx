import { Flex, Form, InputNumber, Select, Switch, Typography } from "antd";
import { groups } from "./targets";
import { required } from "./Fields";
const help: Record<string, string> = {
  excess: "到期收益减去信号日股票池等权收益。",
  return: "次日开盘买入，第 N 日收盘的价格收益率。",
  industry_excess:
    "按信号日已知的行业归属，减去池内同行等权收益。同行不足两只时跳过。",
  peak: "持有期最高价相对买入价的涨幅，不保证能在最高价成交。",
  up: "到期收益严格大于零的概率。",
  threshold: "到期收益严格超过门槛的概率，途中触及不算达标。",
  outperform: "到期收益超过股票池等权收益的概率，至少需要两只股票。",
  topk: "到期收益进入同池前 K 名的概率。已结算股票须多于 K 只，同收益按代码升序。",
  percentile: "到期收益在同池中的升序平均名次除以有效数量，越高越强。",
  adverse: "持有期最低价相对买入价的最大亏损幅度，按浮亏小的优先。",
  volatility: "买入日至到期的日收益样本标准差，不年化。低波动优先。",
  direction: "超过正阈值为上涨，低于负阈值为下跌，含边界的中间区间为震荡。",
  barrier:
    "从买入后下一交易日判断止盈、止损或到期。跳空看开盘，日内双触发按止损优先。波动调整按近 20 日波动率与 2% 的比值缩放，限制为 0.5～2 倍。",
};
function parameter(
  name: string,
  label: string,
  value: number,
  min: number,
  max: number,
  integer = false,
) {
  return (
    <Form.Item
      preserve={false}
      initialValue={value}
      name={["learning", name]}
      label={label}
      rules={[
        { required: true, type: integer ? "integer" : "number", min, max },
      ]}
    >
      <InputNumber
        min={min}
        max={max}
        precision={integer ? 0 : 2}
        step={integer ? 1 : 0.1}
      />
    </Form.Item>
  );
}
/** 按目标切换条件参数，预览、训练共用数据集的冻结配置。 */
export function TargetFields() {
  const form = Form.useFormInstance();
  const kind = Form.useWatch(["learning", "target"], form);
  const scaled = Form.useWatch(["learning", "scale_barriers"], form);
  const minimum = kind === "volatility" || kind === "barrier" ? 2 : 1;
  return (
    <>
      <Flex wrap gap={16}>
        <Form.Item
          label="预测目标"
          name={["learning", "target"]}
          rules={required}
        >
          <Select
            showSearch
            optionFilterProp="label"
            style={{ width: 210 }}
            options={groups}
          />
        </Form.Item>
        <Form.Item
          label="预测周期（交易日）"
          name={["learning", "horizon"]}
          dependencies={[["learning", "target"]]}
          rules={[
            {
              required: true,
              type: "integer",
              min: minimum,
              max: 60,
              message: "请输入 " + minimum + "～60 个交易日",
            },
          ]}
        >
          <InputNumber min={minimum} max={60} precision={0} />
        </Form.Item>
        {kind === "threshold" &&
          parameter("threshold_pct", "收益门槛（%）", 3, 0, 1000)}
        {kind === "direction" &&
          parameter("neutral_pct", "震荡范围（±%）", 1, 0.01, 99.99)}
        {kind === "topk" && parameter("top_k", "前 K 名", 10, 1, 6000, true)}
        {kind === "barrier" && (
          <>
            {parameter("profit_pct", "止盈（%）", 8, 0.01, 1000)}
            {parameter(
              "loss_pct",
              "止损（%）",
              4,
              0.01,
              scaled ? 49.99 : 99.99,
            )}
            <Form.Item
              name={["learning", "scale_barriers"]}
              label="波动调整"
              valuePropName="checked"
              initialValue={false}
              preserve={false}
            >
              <Switch />
            </Form.Item>
          </>
        )}
      </Flex>
      <Typography.Text type="secondary">
        次日开盘至 T+N 收盘 · {help[kind]}
      </Typography.Text>
    </>
  );
}
