/** 沿用已有别名格式，类型只取明确标注，普通营业部不推断身份。 */
export function seatType(label?: string | null, name = "") {
  if (name.includes("机构专用")) return "机构";
  const kind = label?.match(/^(机构|游资)[：:]\s*\S/)?.[1];
  return kind === "游资" && name.includes("股通专用") ? undefined : kind;
}

/** 列表和表单将类型与研究别名分开展示。 */
export function seatAlias(label?: string | null) {
  return label?.replace(/^(机构|游资)[：:]\s*(?=\S)/, "");
}
