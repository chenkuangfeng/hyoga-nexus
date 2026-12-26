/** 与后端入口标识对应，保留未知来源原值便于核对历史数据。 */
export function providerName(key: string | null) {
  if (!key) return "—";
  return (
    (
      {
        tencent: "腾讯行情",
        tencent_web: "腾讯备用",
        eastmoney: "东方财富",
      } as Record<string, string>
    )[key] ?? key
  );
}
