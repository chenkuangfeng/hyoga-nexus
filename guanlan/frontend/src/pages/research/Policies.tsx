import { useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Collapse,
  InputNumber,
  Popconfirm,
  Select,
  Space,
} from "antd";
import {
  Template,
  Rule,
  Options,
  Dashboard,
  labels,
  opts,
  layout,
} from "./model";

function TemplateEditor({
  value,
  change,
  data,
  dynamic = false,
}: {
  value: Template;
  change: (value: Template) => void;
  data: Dashboard;
  dynamic?: boolean;
}) {
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Space wrap>
        <Select
          aria-label="来源"
          style={{ minWidth: 150 }}
          options={opts(["auto", ...data.providers])}
          value={value.source}
          onChange={(source) => change({ ...value, source })}
        />
        <Checkbox
          checked={value.automatic}
          onChange={(e) => change({ ...value, automatic: e.target.checked })}
        >
          每小时检查增量
        </Checkbox>
      </Space>
      <Select
        aria-label="模板数据集"
        style={{ width: "100%" }}
        mode="multiple"
        value={Object.keys(value.windows)}
        options={opts(data.datasets)}
        onChange={(names: string[]) =>
          change({
            ...value,
            windows: Object.fromEntries(
              names.map((k) => [k, value.windows[k] || 365]),
            ),
          })
        }
      />
      {!dynamic && (
        <div style={layout}>
          {Object.entries(value.windows).map(([k, v]) => (
            <label key={k}>
              {k}{" "}
              <InputNumber
                aria-label={k + "回溯天数"}
                min={1}
                max={7305}
                value={v}
                onChange={(x) =>
                  change({
                    ...value,
                    windows: { ...value.windows, [k]: x || 1 },
                  })
                }
              />{" "}
              天
            </label>
          ))}
        </div>
      )}
    </Space>
  );
}

/** 配置各层历史窗口和动态规则，保存前保留本地草稿。 */
export function Policies({
  data,
  save,
}: {
  data: Dashboard;
  save: (v: Options) => void;
}) {
  const [value, set] = useState(data.options);
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Alert
        type="info"
        message="公共任务由计划任务管理。模板只展开有效成员，停用来源同时影响原有采集任务。"
      />
      <Space wrap>
        停用来源
        <Select
          mode="multiple"
          aria-label="停用来源"
          style={{ minWidth: 230 }}
          value={value.disabled}
          options={opts(data.providers)}
          onChange={(disabled) => set({ ...value, disabled })}
        />
        跨池上限
        <InputNumber
          min={1}
          max={300}
          value={value.cap}
          onChange={(v) => set({ ...value, cap: v || 1 })}
        />
      </Space>
      <Collapse
        items={[
          ...(["deep", "light"] as const).map((k) => ({
            key: k,
            label: labels[k] + "模板",
            children: (
              <TemplateEditor
                data={data}
                value={value[k]}
                change={(t) => set({ ...value, [k]: t })}
              />
            ),
          })),
          ...Object.entries(value.rules).map(([name, r]) => {
            const patch = (p: Partial<Rule>) =>
              set({
                ...value,
                rules: { ...value.rules, [name]: { ...r, ...p } },
              });
            return {
              key: name,
              label: name + "规则 · " + (r.enabled ? "已启用" : "未启用"),
              children: (
                <Space direction="vertical" style={{ width: "100%" }}>
                  <Checkbox
                    checked={r.enabled}
                    onChange={(e) => patch({ enabled: e.target.checked })}
                  >
                    启用规则
                  </Checkbox>
                  <div style={layout}>
                    {(
                      [
                        "limit",
                        "priority",
                        "history",
                        "lifetime",
                        "threshold",
                      ] as const
                    )
                      .filter(
                        (k) =>
                          k !== "threshold" ||
                          !["关注席位", "重点题材"].includes(name),
                      )
                      .map((k) => (
                        <label key={k}>
                          {
                            {
                              limit: "标的上限",
                              priority: "优先级",
                              history: "回补交易日",
                              lifetime: "有效交易日",
                              threshold:
                                name === "异动"
                                  ? "绝对涨跌幅（小数）"
                                  : name === "人气"
                                    ? "排名上限"
                                    : "最低连板数",
                            }[k]
                          }{" "}
                          <InputNumber
                            value={r[k]}
                            onChange={(v) => v !== null && patch({ [k]: v })}
                          />
                        </label>
                      ))}
                  </div>
                  {["关注席位", "重点题材"].includes(name) && (
                    <Select
                      style={{ width: "100%" }}
                      mode="tags"
                      placeholder={
                        name === "关注席位" ? "营业部代码" : "涨停池行业名称"
                      }
                      value={r.values}
                      onChange={(values) => patch({ values })}
                    />
                  )}
                  <TemplateEditor
                    dynamic
                    data={data}
                    value={r.template}
                    change={(template) => patch({ template })}
                  />
                </Space>
              ),
            };
          }),
        ]}
      />
      <Popconfirm
        title="应用新版本并取消旧版本排队任务？"
        onConfirm={() => save(value)}
      >
        <Button type="primary">保存策略</Button>
      </Popconfirm>
    </Space>
  );
}
