import { QueryClient } from "@tanstack/react-query";

/**
 * 全局 TanStack Query 客户端。
 * 独占服务端事实缓存，禁用盲目自动重试以避免限流放大或过期会话风暴。
 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: false,
      refetchOnWindowFocus: false,
    },
  },
});

const ERROR_MESSAGES: Record<string, string> = {
  valuation_missing: "该估值快照不存在",
  terminal_growth: "永续增长率必须低于 WACC，请核对两项假设",
  discount_method: "请选择一种折现率计算方式，WACC 应大于 0 且不超过 100%",
  document_changed: "索引已变化或来源已停用，请刷新候选列表",
  document_unavailable: "原文不可用，请检查来源、文件格式及大小限制",
  quant_parent:"请先发布通用模型并选择沪深京证券",
  quant_no_ai:"未配置本机 Ollama 模型，请配置 GUANLAN_DRAGON_MODEL",
  quant_ai_invalid:"本机模型不可用或返回内容不符合参数要求",
  quant_review:"未通过验证或通用模型版本已变化，请检查实验报告",
  quant_finished:"任务已经结束",
  quant_missing:"找不到研究记录",
  score_busy:"该版本正在计算，请稍后重试",
  score_version_missing:"评分版本不存在",
  score_version_exists:"版本已存在，请另选版本号",
  score_day_not_closed:"所选日期尚未收盘入库",
  outside_watchlist:"仅可计算自选股票",
  archive_busy: "该股票仍有采集任务，请在任务中心取消或等待结束后重试",
  archive_changed: "归档已变化，未删除数据。请刷新列表后重试",
  screen_duplicate: "策略名称已存在，请换一个名称",
  screen_scope_changed: "股票或分组已移除，请刷新后重试",
  invalid_stock_groups: "没有匹配的个股项目，请检查计划任务中勾选的数据集",
  stock_sync_conflict: "该股正在执行不同范围或刷新模式的同步，请在任务结束后重试",
  scope_changed: "授权范围已变化，请重新选择有效区间",
  no_historical_snapshot: "该实时来源不支持历史回放",
  source_disabled: "该来源已停用",
  retry_unavailable: "上次执行或计划范围已变化，请刷新诊断",
  capacity: "容量不足，请检查磁盘保留量和在途预留",
  pools_unavailable: "请检查榜单日期、「资金流向与市场情绪」的来源设置及运行状态。",
  members_unavailable: "日期超出回溯范围、来源不可用或基础任务正在执行。",
  gap_unavailable: "缺口已变化、超出计划范围或任务正在执行，请刷新覆盖后重试。",
  unsupported_source:"当前来源暂不支持所选数据集或市场",
  no_checkpoint: "最近一次计划没有可续采的中断任务",
  no_history: "所选项目不支持历史回放，请直接执行计划",
  busy_or_empty: "请设置任务范围或等待当前同步结束",
  invalid_login: "密码错误或尚未初始化账号",
  invalid_input: "请检查名称、说明和证券代码格式",
  invalid_schedule:
    "执行频率配置无效：请检查时间格式、固定间隔下限（不少于 15 分钟）或 5 位 Cron 表达式",
  missing_master_key: "服务端未配置主密钥",
  not_active: "当前没有排队或运行中的任务",
  not_in_watchlist: "该证券不在日线任务范围内",
  not_found: "请求的记录不存在或已被移除",
};

/** 计划读取仅展示安全错误分类和请求编号，代理返回的 HTML 不直接显示。 */
function planReadError(response: Response, code?: string) {
  const id = response.headers.get("X-Request-Id");
  const reason = code === "plan_schema_unavailable"
    ? "计划依赖的表或字段缺失，请核对观澜数据库连接和迁移版本。"
    : code === "plan_records_missing"
      ? "六项采集计划的基础记录不完整，请核对 collection_plan 表。"
      : response.status === 404
        ? "未找到计划接口，请核对前后端版本及代理地址。"
        : response.ok
          ? "响应格式异常，请核对 /api 代理和前后端版本。"
          : [502, 504].includes(response.status)
            ? "网关未能从观澜服务取得有效响应，请检查服务及代理连接。"
            : "请核对观澜 API 日志。";
  return new Error(`GET /api/v1/plans · HTTP ${response.status} · ${reason}` +
    (id && /^[a-f0-9]{32}$/.test(id) ? " 请求编号 " + id : ""));
}

/** 复盘目录只暴露状态、已知错误含义和请求编号。 */
function reviewDirectoryError(response: Response, code?: string) {
  const id = response.headers.get("X-Request-Id");
  const reason =
    code === "review_schema_unavailable"
      ? "复盘所需的表或字段不可用。请核对观澜数据库连接和迁移版本（复盘表始于 029）。"
      : response.status === 404
        ? "没有找到复盘接口，请核对前后端版本和代理地址。"
        : response.ok
          ? "接口未返回有效 JSON，请检查 /api 代理配置。"
          : "请查看观澜 API 日志。若没有对应请求，请检查前端代理和后端连接。";
  return new Error(
    `GET /api/v1/reviews · HTTP ${response.status} · ${reason}` +
      (id && /^[a-f0-9]{32}$/.test(id) ? " 请求编号 " + id : ""),
  );
}

/** 非 JSON 网关错误和 API 故障只展示固定提示，不回显查询参数、响应正文或堆栈。 */
function responseError(response: Response, method: string, path: string, code = "") {
  if (method === "GET" && path === "plans") return planReadError(response, code);
  if (path === "reviews") return reviewDirectoryError(response, code);
  const id = response.headers.get("X-Request-Id");
  const reason = code === "database_schema_unavailable"
    ? "数据库缺少表或字段，请核对数据库连接和迁移版本。"
    : code === "database_unavailable"
      ? "数据库连接失败，请检查数据库服务和连接配置。"
      : response.ok
        ? "接口未返回有效 JSON，请核对代理地址和前后端版本。"
        : [502, 504].includes(response.status)
          ? "网关连接异常，请检查观澜服务和代理。"
          : "请求失败，请检查观澜 API 日志及代理连接。";
  const resource = path.split(/[/?#]/)[0];
  return new Error(`${method} /api/v1/${resource} · HTTP ${response.status} · ${reason}` +
    (id && /^[a-f0-9]{32}$/.test(id) ? " 请求编号 " + id : ""));
}

/**
 * 只向同源 `/api/v1/` 服务发起请求。
 * 自动附加 `X-Guanlan` 防跨站请求伪造头及任务提交幂等键；
 * 服务端会话失效返回 401 时立即清理本地个人数据缓存。
 */
export async function request<T = unknown>(
  path: string,
  method = "GET",
  payload?: unknown,
): Promise<T | null> {
  const needsIdempotency =
    method === "POST" && ["/run", "/diagnostics"].some(end => path.split("?")[0].endsWith(end));

  const readingPlans = method === "GET" && path === "plans";
  const response = await fetch("/api/v1/" + path, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-Guanlan": "1",
      ...(needsIdempotency ? { "Idempotency-Key": crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("") } : {}),
    },
    body: payload !== undefined ? JSON.stringify(payload) : undefined,
  }).catch((error) => {
    if (readingPlans) throw new Error("GET /api/v1/plans · 无法连接，请检查网络和服务地址。");
    throw error;
  });

  if (response.status === 401 && path !== "login") {
    queryClient.removeQueries({ queryKey: ["market"] });
    queryClient.removeQueries({ queryKey: ["collection"] });
    queryClient.removeQueries({ queryKey: ["reviews"] });
    queryClient.removeQueries({ queryKey: ["dragon"] });
    queryClient.removeQueries({ queryKey: ["selection"] });
    queryClient.removeQueries({queryKey:["workbench"]});
    queryClient.removeQueries({ queryKey: ["quant"] });
    queryClient.removeQueries({ queryKey: ["documents"] });
    queryClient.removeQueries({ queryKey: ["sentiment"] });
    queryClient.setQueryData(["workspace"], null);
    return null;
  }

  const body = (await response.json().catch(() => {
    throw responseError(response, method, path);
  })) as { detail?: string } & T;
  if (!response.ok) {
    const detail = typeof body?.detail === "string" ? body.detail : "";
    if (response.status >= 500 && !Object.prototype.hasOwnProperty.call(ERROR_MESSAGES, detail)) {
      throw responseError(response, method, path, detail);
    }
    if (readingPlans) throw planReadError(response, detail);
    if (path === "reviews") throw reviewDirectoryError(response, detail);
    throw new Error(ERROR_MESSAGES[detail] ?? (response.status < 500 && /[一-龥]/u.test(detail) ? detail : "服务暂不可用"));
  }
  if (readingPlans && (!Array.isArray(body) || !body.length || body.some(
    (row) => !Array.isArray(row?.datasets) || !row.configured || !Array.isArray(row.batch) || !Array.isArray(row.batch_only) || !Array.isArray(row.active)
  ))) throw planReadError(response);
  return body;
}
