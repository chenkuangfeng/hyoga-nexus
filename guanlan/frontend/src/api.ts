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
  busy_or_empty: "请先添加股票或等待当前同步结束",
  invalid_login: "密码错误或尚未初始化账号",
  duplicate_pool: "该清单名称已存在",
  invalid_input: "请检查名称和证券代码格式",
  missing_master_key: "服务端未配置主密钥",
  not_active: "任务状态已变化",
  not_in_watchlist: "该证券不在当前有效清单内",
  not_found: "请求的记录不存在或已被移除",
};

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
  const response = await fetch("/api/v1/" + path, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-Guanlan": "1",
      ...(path === "jobs" || (path === "daily-sync" && method === "POST")
        ? { "Idempotency-Key": crypto.randomUUID() }
        : {}),
    },
    body: payload !== undefined ? JSON.stringify(payload) : undefined,
  });

  if (response.status === 401 && path !== "login") {
    queryClient.removeQueries({ queryKey: ["market"] });
    queryClient.setQueryData(["workspace"], null);
    return null;
  }

  const body = (await response.json()) as { detail?: string } & T;
  if (!response.ok) {
    const detail = typeof body?.detail === "string" ? body.detail : "";
    throw new Error(ERROR_MESSAGES[detail] ?? "服务暂不可用");
  }
  return body;
}
