/** 按日期倒序输入本地收盘价。固定窗口内缺值时拒绝跨缺口拼接。 */
export function measureTrend(closes: number[]) {
  const prices = closes.slice(0, 21).reverse();
  if (prices.length < 21 || prices.some((p) => !Number.isFinite(p) || p <= 0))
    return null;
  let peak = prices[0],
    drawdown = 0,
    distance = 0,
    rises = 0,
    falls = 0;
  for (let i = 1; i < prices.length; i++) {
    const delta = prices[i] - prices[i - 1];
    distance += Math.abs(delta);
    if (delta > 0) rises++;
    if (delta < 0) falls++;
    // 仅与此前峰值比较，避免把先低后高误判为回撤。
    peak = Math.max(peak, prices[i]);
    drawdown = Math.max(drawdown, (peak - prices[i]) / peak);
  }
  const net = prices[20] - prices[0];
  return {
    score: distance ? Math.round(50 + (50 * net) / distance) : 50,
    change: net / prices[0],
    drawdown,
    rises,
    falls,
  };
}
