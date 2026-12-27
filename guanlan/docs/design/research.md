# 来源管理和质量报告

「采集管理 → 计划任务 → 来源管理」显示最近 100 次已结束任务的尝试与失败次数、冷却期和最近探测结果。停用对十三组任务、腾讯自选刷新及主动探测生效。手动探测只读固定公开样本，成功缓存五分钟，失败一分钟，不能证明其他市场和完整历史可用。

## 授权平台

先为 API 与 Worker 设置相同的 GUANLAN_MASTER_KEY。在来源管理中搜索平台并选择「配置凭据」，[同花顺 iFinD](https://quantapi.51ifind.com/) 填写超级命令中的 refresh_token，[Tushare Pro](https://tushare.pro/user/token) 填写个人 Token。复用凭据标识 ifind、tushare_pro，加密保存，不回显。更换后清除旧探测，后续任务使用新凭据。已配置仅表示存在凭据。

「探测」只取 SH.600519 最近十个自然日的日线，iFinD 先兑换访问令牌。计划配置中显式选择平台并勾选日线，核对范围、回溯年限和限速后保存。探测、采集、重试与补采均可能消耗额度，自动择源排除这两个平台。仅支持沪深 A 股不复权日线，已用模拟响应验证，真实账号权限和返回口径待核验。

[授权适配器](../../backend/src/guanlan/collection/licensed.py) 通过固定 HTTPS 地址请求行情，iFinD 访问令牌仅在本次任务内复用，Tushare daily 将手换算为股、千元换算为元。服务端仅返回稳定错误码。

## 质量报告

「数据中心 → 数据浏览 → 导出质量报告」下载 quality.csv。报告按已配置计划的证券范围和日期窗口统计各市场 P0 基础字段，不受页面筛选影响。列出候选来源、实收区间、实际来源、字段映射及空值数。unconfigured 表示未配置，empty 表示范围内无记录，observed 仅表示有记录。

浏览器会话使用 `/api/v1/research`，写请求需 X-Guanlan。GET 根路径读取来源状态，PUT options 更新停用列表，POST probe/{provider} 探测，GET quality.csv 导出。MCP 探针令牌无上述权限。实现见 [research 包](../../backend/src/guanlan/research/)。

迁移 013 后按业务键更新最新值，不新增观测版本。历史记录及已停用的旧配置只保留在库中。回退旧程序会恢复旧调度，需要先核对配置。
