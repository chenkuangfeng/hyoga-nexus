import { Flex, Typography } from "antd";
import type { ReactNode } from "react";
import { PageFrame, type PageProps } from "./PageFrame";

/** 紧凑单行列表；图表、表单和详情使用允许多行内容的 PageFrame。 */
export function ListPage({ className, ...props }: PageProps) {
  return (
    <PageFrame
      {...props}
      className={["gl-list-page", className].filter(Boolean).join(" ")}
    />
  );
}

/** 用当前结果数量标识表格，附加信息仅说明本次数据范围。 */
export function ListSummary({
  count,
  unit,
  children,
}: {
  count: number;
  unit: string;
  children?: ReactNode;
}) {
  return (
    <Flex align="center" wrap gap={12} className="gl-list-summary">
      <span>
        共 <strong>{count}</strong> {unit}
      </span>
      {children && (
        <Typography.Text type="secondary">{children}</Typography.Text>
      )}
    </Flex>
  );
}
