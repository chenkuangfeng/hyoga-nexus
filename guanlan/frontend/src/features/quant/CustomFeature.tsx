import { useState } from "react";
import { Alert, Button, Flex, Input, Typography } from "antd";
import { useQueryClient } from "@tanstack/react-query";
import { request } from "../../api";
/** 预览和注册走同一个后端白名单，预览值仅用于验证算式。 */
export function CustomFeature({
  add,
  initial,
  standalone,
}: {
  initial?: { formula: string; description: string };
  standalone?: boolean;
  add: (key: string) => void;
}) {
  const [code, setCode] = useState(""),
    [description, setText] = useState(initial?.description ?? ""),
    [formula, setFormula] = useState(initial?.formula ?? "(close-open)/open"),
    [sample, setSample] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const client = useQueryClient();
  async function run(save: boolean) {
    setBusy(true);
    setError("");
    try {
      const r = await request<{ key: string; sample: (number | null)[] }>(
        "quant/features?save=" + save,
        "POST",
        { code, description, formula },
      );
      if (!r) return;
      if (save) {
        await client.invalidateQueries({ queryKey: ["quant"], exact: true });
        add(r.key);
      } else
        setSample(r.sample.map((x) => x?.toPrecision(5) ?? "缺失").join("、"));
    } catch (e) {
      setError((e as Error).message + "。请检查编号是否重复、公式字段与窗口。");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Flex
      vertical
      gap={12}
      onChange={() => {
        setSample("");
        setError("");
      }}
    >
      <Typography.Text strong>自定义日线特征</Typography.Text>
      <Input
        aria-label="特征编号"
        placeholder="英文编号，字母开头，最多16位"
        maxLength={16}
        value={code}
        onChange={(e) => setCode(e.target.value)}
      />
      <Input
        aria-label="中文说明"
        placeholder="中文名称及含义"
        maxLength={96}
        value={description}
        onChange={(e) => setText(e.target.value)}
      />
      <Input
        aria-label="计算表达式"
        value={formula}
        maxLength={176}
        onChange={(e) => setFormula(e.target.value)}
      />
      <Typography.Text type="secondary">
        可用
        open、high、low、close、volume、vwap、main_net_inflow、main_net_ratio、market_cap、roe、pe、pb，四则运算、abs、log、cs_rank
        及 ts_mean、ts_std、ts_delay、ts_delta、ts_max、ts_min、ts_sum。窗口为
        1～60 日，例如 ts_mean(close,5)/close。
      </Typography.Text>
      {error && <Alert message={error} type="error" />}
      {sample && <Alert message={"合成行情最后三行 · " + sample} />}
      <Flex gap={8}>
        <Button
          loading={busy}
          disabled={!code || !description || !formula}
          onClick={() => run(false)}
        >
          校验并预览
        </Button>
        <Button
          type="primary"
          loading={busy}
          disabled={!sample}
          onClick={() => run(true)}
        >
          {standalone ? "保存到因子中心" : "保存到因子中心并选中"}
        </Button>
      </Flex>
      <Typography.Text type="secondary">
        {initial
          ? "请填写新编号，原因子保持不变。"
          : "保存后编号和表达式固定。"}
      </Typography.Text>
    </Flex>
  );
}
