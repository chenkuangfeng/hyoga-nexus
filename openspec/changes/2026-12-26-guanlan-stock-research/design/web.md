# React 个人工作台 · 方案 A

## 布局及交互

前端独立 SPA。ProLayout 左侧导航，顶部股票代码、名称和拼音搜索、市场时钟、刷新、主题和设置。PageContainer 管标题与操作，Tabs 组织个股，Drawer 显示证据，返回保留筛选与列表位置。个人版无需 Node 服务、Umi、SSR 或共享 Nexus Vue 组件。

| 路由 | 页面与主要控件 |
|---|---|
| / 与 /market | 沪深港指数卡、走势、宽度、行业热图、RRG、资金、自选报价、公告研报、风险与异动；点击板块进入成分列表 |
| /watchlist | 自选分组、快速加星、分档清单、CSV 导入、指数订阅、条件监控、提醒和异动历史。模板编辑支持自定义类别、回溯期、有效期、动态池限额和自动同步。预估新增请求和容量后可保存或立即同步；临时标的显示剩余时间、延期及转入清单 |
| /stock/:id | 价格、涨跌、成交额、市值、PE/PB 顶栏；概览、K 线、公司、财务、估值、资金筹码、龙虎榜、股东机构、公告研报、风险及研究记录。图表旁列 ROE、毛利率、利润增长、负债率和估值分位 |
| /sentiment | 情绪仪表盘、天梯、晋级、盈亏效应、竞价、风险偏好、周期、历史回放与参数版本 |
| /hotspots、/stock/:id/hotspots | 题材与个股排行、产业链、轮动、热点与逻辑、正反证据、事件时间轴和日历 |
| /daily-review | 每日复盘中心，切换日期、快照和修订，联动三模块、笔记及联合研究 |
| /hot-money | 游资雷达 11 页见专题，首屏摘要 → 排行和题材 → 可筛选明细；买卖两侧对照与原始证据抽屉 |
| /screener | QueryFilter 切换基本面、技术与自定义条件，保存、重跑、导入自选 |
| /documents、/research | 公告/研报检索、原文定位、正反证据、报告、案例、预测复盘、评分及个人笔记 |
| /quant、/backtests | 因子管理和评价、模型目录、策略编辑与版本差异、StepsForm 回测向导、进度、交易清单、净值回撤归因及多结果比较 |
| /portfolio | EditableProTable 编辑组合权重，收益归因、相关性、风险、优化前后和约束冲突 |
| /data、/settings | 来源凭据及探测、覆盖、质量、采集、分池覆盖、配额、缺口、受保护与可回收空间、修订、备份恢复、个人账号、权限、API 凭据、MCP 服务、调度、审计 |

## 组件与状态所有权

Vite、React、TypeScript、React Router、Ant Design、ProComponents、Ant Design Icons、CSS Modules 与 Design Token。src 下 app 入口，layouts/router、pages、components/common、financial、charts、hooks、stores、api/generated、types、utils、theme、tests。ProTable 使用受控 dataSource、loading 与分页；ProForm/DrawerForm/ModalForm 管编辑，ProList 列资料，ProCard/ProDescriptions 展示摘要与详情。

FastAPI OpenAPI → openapi-typescript → Axios 客户端。TanStack Query 独占服务端缓存、取消、分页与刷新。键含主体、市场、证券、日期、模式、快照、复权、币种与参数；切股取消旧请求，旧结果不覆盖，退出清私有缓存。URL 保存可分享的研究条件，Zustand 管主题、侧栏、偏好和临时联动。Day.js 处理日期，decimal.js 按需展示，前端不重复实现研究公式。

建议缓存字典行业 24 小时、历史与财务 1 小时、公告 5 分钟、当日日线 1 分钟、交易中行情 5–15 秒、运行任务 2–5 秒；已完成结果按版本缓存。闭市降频，隐藏页暂停，SSE 在线停止相应轮询，必要时 WebSocket 行情。客户端刷新只读后端缓存，版本变更主动失效。

KLineChart 先验证分时、分钟、日周月、多副图、十字光标、历史分页、标注、趋势线与支撑压力绘图、服务端自定义指标、深浅色和卸载释放；未通过再评估 Lightweight Charts，主引擎只选一个。ECharts 用于财务折柱、构成、热图、雷达、散点、树图、箱线、筹码横条、收益分布、瀑布归因、净值和敏感性矩阵。关系网和桑基图按需加载。

## 体验验收

默认浅色可切深色，红涨绿跌可反转，带正负号、标签及文本。数字等宽、右对齐，万亿缩放保留原值，金额、倍数、百分比、币种及时区明确。空值显示双短线及原因。加载骨架、空结果、权限不足、部分失败、过期数据和离线各有独立状态，保留最后成功时间。键盘可走完筛选、开关抽屉与返回；正文对比度至少 4.5:1，图表提供表格替代。窄屏导航折叠、面板堆叠、表格局部滚动，触控目标约 44px。

ESLint、Prettier、类型检查、Vitest、构建及 Playwright 覆盖深链刷新、市场同码、快速切股、主题、日期回放、导入失败、重复提交、任务断线、证据撤权。真实接口另测，不以模拟响应替代。
