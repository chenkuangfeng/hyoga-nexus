/** 仅使用明确标注，陆股通渠道不推断资金国籍。 */
export const seatTypes = ["机构", "游资", "陆股通", "外资", "量化", "券商自营"];
const prefix = new RegExp("^(" + seatTypes.join("|") + ")[：:]\\s*(?=\\S)");

export function seatType(label?: string | null, name = "") {
  if (name === "机构" || name.includes("机构专用")) return "机构";
  if (/^(沪股通|深股通|陆股通)(专用)?$/.test(name)) return "陆股通";
  return label?.match(prefix)?.[1];
}

/** 列表和表单将类型与研究别名分开展示。 */
export function seatAlias(label?: string | null) {
  return label?.replace(prefix, "");
}
