/** 与后端入口标识对应，保留未知来源原值便于核对历史数据。 */
export function providerName(key: string | null) {
  if (!key) return "—";
  return (
    (
      {
        tencent: "腾讯行情",
        tencent_web: "腾讯备用",
        eastmoney: "东方财富",
        sina: "新浪", ths: "同花顺", baostock: "BaoStock", cninfo: "巨潮资讯", csv: "本地 CSV",
      } as Record<string, string>
    )[key] ?? key
  );
}
