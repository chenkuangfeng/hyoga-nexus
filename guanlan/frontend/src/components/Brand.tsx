/**
 * 观澜品牌标识组件。
 * 支持侧边栏折叠仅显示 SVG 徽标、展开显示双语名称，自动跟随当前主题主色与导航深浅文本色。
 */
export function BrandLogo({ primaryColor = "#087c72" }: { primaryColor?: string }) {
  return (
    <svg
      width="32"
      height="32"
      viewBox="0 0 40 40"
      aria-hidden="true"
      className="gl-brand-logo"
    >
      <rect width="40" height="40" rx="10" fill={primaryColor} />
      <path
        d="M6 21Q11 12 18 19T34 15M6 28Q11 19 18 26T34 22"
        stroke="white"
        strokeWidth="3"
        strokeLinecap="round"
        fill="none"
      />
    </svg>
  );
}

export function Brand({
  primaryColor = "#087c72",
  collapsed = false,
  lightText = false,
}: {
  primaryColor?: string;
  collapsed?: boolean;
  lightText?: boolean;
}) {
  return (
    <span className={`gl-brand${lightText ? " gl-brand-light" : ""}`}>
      <BrandLogo primaryColor={primaryColor} />
      {!collapsed && (
        <span className="gl-brand-text">
          <span className="gl-brand-cn">观澜</span>
          <small className="gl-brand-en">GUANLAN</small>
        </span>
      )}
    </span>
  );
}
