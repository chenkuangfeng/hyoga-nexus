import { useQuery } from "@tanstack/react-query";
import {
  Flex,
  Form,
  Select,
  InputNumber,
  Switch,
  Typography,
  Button,
} from "antd";
import { request } from "../../api";
import { required } from "./Fields";

const scopes = {
  all: "全市场",
  watch: "我的自选股",
  symbols: "指定股票",
  index: "指数成分",
  industry: "行业",
  concept: "概念板块",
  dragon: "龙虎榜",
};
const indices = {
  "000300": "沪深300",
  "000905": "中证500",
  "000016": "上证50",
};
const options = (items: Record<string, string>) =>
  Object.entries(items).map(([value, label]) => ({ value, label }));
export type Pool = {
  scope: keyof typeof scopes;
  age: number;
  indices: (keyof typeof indices)[];
  symbols: string[];
  subjects: string[];
  dragon_days: number;
  groups: number[];
  fixed: boolean;
};

/** 列表和模型抽屉展示同一数据集定义。 */
export function poolLabel(p?: Pool) {
  if (!p) return scopes.all;
  const detail =
    p.scope === "dragon"
      ? "近 " + p.dragon_days + " 个交易日"
      : p.scope === "watch"
        ? p.groups.length
          ? p.groups.length + " 个分组"
          : "全部分组"
        : p.scope === "index"
          ? p.indices.map((i) => indices[i]).join("、")
          : p.scope === "symbols"
            ? p.symbols.length + " 只"
            : p.subjects?.join("、");
  return [scopes[p.scope], detail].filter(Boolean).join(" · ");
}

/** 六位 A 股代码可直接粘贴，带市场前缀的代码保持原市场。 */
function normalize(values: string[]) {
  return [
    ...new Set(
      values.map((code) => {
        const s = code.trim().toUpperCase();
        return /^\d{6}$/.test(s)
          ? (/^[489]/.test(s) ? "BJ." : s.startsWith("6") ? "SH." : "SZ.") + s
          : s;
      }),
    ),
  ];
}

/** 单选来源，切换时清除旧条件，避免隐藏字段影响预览。 */
export function UniverseFields({
  research,
}: { research?: "factor" | "event" | "diagnostic" } = {}) {
  const form = Form.useFormInstance();
  const scope = Form.useWatch(["pool", "scope"], form) as Pool["scope"];
  const { data, isError, isLoading } = useQuery({
    queryKey: ["quant/universes"],
    queryFn: () =>
      request<{
        groups: { label: string; value: number }[];
        industry: string[];
        concept: string[];
      }>("quant/universes"),
    enabled: ["watch", "industry", "concept"].includes(scope),
  });
  return (
    <>
      <Flex gap={16} wrap align="start">
        <Form.Item label="股票范围" name={["pool", "scope"]} initialValue="all">
          <Select
            options={options(scopes)}
            style={{ width: 165 }}
            onChange={(value) =>
              form.setFieldValue("pool", {
                scope: value,
                age: form.getFieldValue(["pool", "age"]),
                dragon_days: 5,
              })
            }
          />
        </Form.Item>
        {scope === "dragon" && (
          <Form.Item
            label="最近交易日数"
            name={["pool", "dragon_days"]}
            rules={required}
            extra={
              <>
                {[1, 3, 5, 10, 20].map((n) => (
                  <Button
                    size="small"
                    type="link"
                    key={n}
                    onClick={() =>
                      form.setFieldValue(["pool", "dragon_days"], n)
                    }
                  >
                    {n}日
                  </Button>
                ))}
              </>
            }
          >
            <InputNumber
              min={1}
              max={250}
              precision={0}
              suffix="个交易日"
              style={{ width: 210 }}
            />
          </Form.Item>
        )}
        {scope === "watch" && (
          <>
            <Form.Item label="自选分组" name={["pool", "groups"]}>
              <Select
                mode="multiple"
                allowClear
                optionFilterProp="label"
                loading={isLoading}
                options={data?.groups}
                placeholder="全部自选股"
                style={{ width: 245 }}
              />
            </Form.Item>
            {!research && (
              <Form.Item
                label="保存时固定为指定股票"
                name={["pool", "fixed"]}
                valuePropName="checked"
              >
                <Switch />
              </Form.Item>
            )}
          </>
        )}
        {scope === "symbols" && (
          <Form.Item
            label="证券代码"
            name={["pool", "symbols"]}
            normalize={normalize}
            rules={[
              ...required,
              {
                validator: (_, codes: string[] = []) =>
                  codes.every((s) => /^(SH|SZ|BJ)\.\d{6}$/.test(s))
                    ? Promise.resolve()
                    : Promise.reject(new Error("请输入六位代码或 SH.600000")),
              },
            ]}
          >
            <Select
              mode="tags"
              tokenSeparators={[",", "，", " ", "\n", "、", "\t"]}
              allowClear
              maxTagCount={4}
              style={{ width: 330 }}
              placeholder="批量粘贴 600000、SZ.000001"
            />
          </Form.Item>
        )}
        {scope === "index" && (
          <Form.Item
            label="选择指数"
            name={["pool", "indices"]}
            rules={required}
          >
            <Select
              options={options(indices)}
              mode="multiple"
              style={{ width: 300 }}
            />
          </Form.Item>
        )}
        {(scope === "concept" || scope === "industry") && (
          <Form.Item
            label={"选择" + scopes[scope]}
            name={["pool", "subjects"]}
            rules={required}
          >
            <Select
              loading={isLoading}
              mode="multiple"
              allowClear
              maxTagCount={3}
              options={data?.[scope].map((value) => ({ value }))}
              style={{ width: 320 }}
              placeholder="搜索本地成分名称，多选取并集"
              notFoundContent="暂无匹配项，请检查成分采集"
            />
          </Form.Item>
        )}
        <Form.Item name={["pool", "age"]} label="最低上市天数" initialValue={0}>
          <InputNumber min={0} max={10000} precision={0} />
        </Form.Item>
      </Flex>
      {isError && (
        <Typography.Text type="danger">
          本地分组和成分目录加载失败
        </Typography.Text>
      )}
      <Typography.Paragraph type="secondary">
        {scope === "dragon"
          ? "每个样本日按市场向前滚动，含当天，休市日不计，重复上榜只算一次。需采集交易日历和龙虎榜。"
          : scope === "watch"
            ? research
              ? "入队时固定当前自选名单，用于历史研究可能引入选择偏差。"
              : "默认每次入队读取自选。固定后保存为证券清单。当前自选用于历史研究可能引入选择偏差。"
            : !research && scope === "symbols"
              ? "单股训练建议选择绝对收益或涨跌方向，单股相对自身的超额收益为零。"
              : scope === "all"
                ? "按下方市场和流动性条件筛选。"
                : "同类成分取并集，仅使用样本日已观测到的成分。"}
      </Typography.Paragraph>
      {research && research !== "diagnostic" && (
        <Typography.Paragraph type="secondary">
          {research === "event"
            ? "只检验所选市场当日上榜且已结算的样本，每日至少 5 只。"
            : "截面检验要求同日有效样本至少 30 只。小范围研究可改用特征诊断。"}
        </Typography.Paragraph>
      )}
    </>
  );
}
