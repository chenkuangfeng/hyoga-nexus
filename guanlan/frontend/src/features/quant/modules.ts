/** 路由键和二级菜单分组共用一份定义。 */
export const groups = [
  ["研究工作台", { home: "研究概览", recent: "最近实验", running: "运行任务" }],
  [
    "因子研究",
    {
      factors: "因子中心",
      lab: "因子实验室",
      study: "因子对比",
      diagnostic: "因子诊断",
      sets: "因子组合",
      mine: "AI 因子挖掘",
      monitor: "因子监控",
    },
  ],
  [
    "模型研究",
    {
      datasets: "数据集",
      training: "模型训练",
      models: "模型中心",
      evaluation: "预测评估",
    },
  ],
  [
    "策略研究",
    { strategies: "策略库", editor: "策略编辑器", search: "参数优化" },
  ],
  [
    "回测中心",
    {
      newtest: "新建回测",
      backtests: "专项回测",
      tasks: "回测任务",
      reports: "回测报告",
      compare: "回测对比",
    },
  ],
  [
    "信号中心",
    {
      pick: "策略选股",
      signals: "模型预测",
      records: "历史信号",
      scenes: "信号订阅",
    },
  ],
] as const;
export const modules: Record<string, string> = Object.assign(
  {},
  ...groups.map(([, items]) => items),
);
