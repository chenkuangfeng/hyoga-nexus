/** 分专题恢复最近一次图表下钻参数。 */
export function drill(path: string) {
  try {
    const raw = sessionStorage.getItem("gl.overview" + path);
    return raw
      ? (JSON.parse(raw) as { day: string; market: "SH" | "SZ" | "BJ" })
      : undefined;
  } catch {
    return undefined;
  }
}
